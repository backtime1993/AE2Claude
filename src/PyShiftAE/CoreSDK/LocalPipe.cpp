#define NOMINMAX
#include "LocalPipe.h"
#include "ScriptJson.h"
#include <windows.h>
#include <sddl.h>
#include <bcrypt.h>
#include <atomic>
#include <thread>
#include <memory>
#include <algorithm>
#include <stdexcept>
#include <cstring>
#pragma comment(lib,"advapi32.lib")
#pragma comment(lib,"bcrypt.lib")

namespace LocalPipe {
namespace {
struct Handle {
    HANDLE h;
    explicit Handle(HANDLE v):h(v){}
    ~Handle(){ if(h && h!=INVALID_HANDLE_VALUE)CloseHandle(h); }
    Handle(const Handle&)=delete;
};
struct LocalBuffer {
    void *p=nullptr;
    ~LocalBuffer(){if(p)LocalFree(p);}
};
struct Channel {
    HANDLE stop=nullptr;
    std::vector<std::thread> workers;
    std::string id;
    std::atomic<int> http{0};
    std::atomic<bool> busy{false};
    Handler handler=nullptr;
};
Channel& state(){static Channel s;return s;}
constexpr uint32_t magic=0x31504541; // AEP1, little endian
constexpr uint32_t maxBody=2u<<20, maxJson=32u<<20, maxPixels=32u<<20;
constexpr DWORD maxWorkers=3;
struct Header {uint32_t tag, op, timeout, size; char session[32];};
static_assert(sizeof(Header)==48);

// Pending I/O is always drained before releasing its OVERLAPPED and buffer.
// A local peer that never reads or finishes a request cannot block unload.
bool transfer(HANDLE pipe, void* buffer, DWORD size, bool writing, ULONGLONG end, bool connect=false){
    Handle done(CreateEventW(nullptr,TRUE,FALSE,nullptr));
    if(!done.h)return false;
    HANDLE events[]={state().stop,done.h};
    auto p=static_cast<unsigned char*>(buffer);
    while(size || connect){
        if(WaitForSingleObject(state().stop,0)!=WAIT_TIMEOUT)return false;
        OVERLAPPED ov{}; ov.hEvent=done.h;
        ResetEvent(done.h);
        DWORD n=0;
        BOOL ok=connect ? ConnectNamedPipe(pipe,&ov) :
            (writing ? WriteFile(pipe,p,size,&n,&ov) : ReadFile(pipe,p,size,&n,&ov));
        if(!ok){
            const DWORD err=GetLastError();
            if(connect && err==ERROR_PIPE_CONNECTED)return true;
            if(err!=ERROR_IO_PENDING)return false;
            auto now=GetTickCount64();
            DWORD wait=connect ? INFINITE : (now>=end?0:static_cast<DWORD>(end-now));
            if(WaitForMultipleObjects(2,events,FALSE,wait)!=WAIT_OBJECT_0+1){
                CancelIoEx(pipe,&ov);
                GetOverlappedResult(pipe,&ov,&n,TRUE);
                return false;
            }
            if(!GetOverlappedResult(pipe,&ov,&n,FALSE))return false;
        }
        if(connect)return true;
        if(!n || n>size)return false;
        p+=n;size-=n;
    }
    return true;
}
Reply reject(const char* kind,const std::string& why,bool notStarted=true){
    return {"{\"ok\":false,\"kind\":"+ScriptJsonQuote(kind)+",\"error\":"+ScriptJsonQuote(why)+
        ",\"outcome\":"+(notStarted?"\"not_started\"":"\"unknown\"")+",\"retrySafe\":false}",{}};
}
Reply run(const Header& h,std::string body) {
    auto& s=state();
    if(h.op==Health){
        return {"{\"ok\":true,\"protocol\":1,\"pid\":"+std::to_string(GetCurrentProcessId())+
            ",\"sessionId\":\""+s.id+"\",\"port\":"+std::to_string(s.http.load())+
            ",\"busy\":"+(s.busy.load()?"true":"false")+"}",{}};
    }
    if(std::memcmp(s.id.data(),h.session,32)!=0)return reject("instance_changed","AE session changed");
    if(!acquire())return reject("busy","AE is executing another operation");
    struct Guard {~Guard(){release();}} guard;
    try{
        return s.handler({static_cast<Op>(h.op),h.timeout,std::move(body)});
    }catch(const std::exception& e){
        std::string msg=e.what();
        return reject("native",msg,msg.find("outcome=not_started")!=std::string::npos);
    }catch(...){return reject("native","Native dispatch failed",false);}
}
void serve(HANDLE pipe){
    Header h{};
    const auto end=GetTickCount64()+5000;
    if(!transfer(pipe,&h,sizeof h,false,end) || h.tag!=magic || h.op>Pixels ||
       !h.timeout || h.timeout>600000 || h.size>maxBody || (h.op==Health && h.size))return;
    std::string body(h.size,'\0');
    if(!transfer(pipe,body.data(),h.size,false,end))return;
    auto reply=run(h,std::move(body));
    size_t bytes=0;
    for(auto& plane:reply.planes)bytes+=plane.size();
    if(reply.json.size()>maxJson || bytes>maxPixels || reply.planes.size()>16)return;
    uint32_t fields[]={magic,static_cast<uint32_t>(reply.json.size()),static_cast<uint32_t>(bytes)};
    auto deadline=GetTickCount64()+15000;
    if(!transfer(pipe,fields,sizeof fields,true,deadline) ||
       !transfer(pipe,reply.json.data(),fields[1],true,deadline))return;
    for(auto& plane:reply.planes)
        if(!transfer(pipe,plane.data(),static_cast<DWORD>(plane.size()),true,deadline))return;
    // DisconnectNamedPipe may discard bytes still in the kernel, so wait for the reader.
    char ack{};
    transfer(pipe,&ack,1,false,GetTickCount64()+1500);
}
void worker(HANDLE raw){
    Handle pipe(raw);
    while(transfer(pipe.h,nullptr,0,false,0,true)){
        try{serve(pipe.h);}catch(...){}
        DisconnectNamedPipe(pipe.h);
    }
}
}
bool acquire(){bool b=false;return state().busy.compare_exchange_strong(b,true);}
bool busy(){return state().busy.load();}
void release(){state().busy=false;}
void registerHttp(int port){state().http=port;}
std::string session(){return state().id;}
void stop(){
    auto& s=state();
    if(!s.stop)return;
    SetEvent(s.stop);
    for(auto& t:s.workers)if(t.joinable())t.join();
    s.workers.clear();CloseHandle(s.stop);s.stop=nullptr;s.id.clear();s.http=0;
}
bool start(Handler handler){
    auto& s=state();
    if(s.stop || !handler)return false;
    // The pipe belongs only to the interactive user's SID. No remote clients.
    HANDLE token=nullptr;
    if(!OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,&token))return false;
    Handle owner(token);
    DWORD count=0;
    GetTokenInformation(token,TokenUser,nullptr,0,&count);
    if(!count)return false;
    std::vector<unsigned char> buf(count);
    if(!GetTokenInformation(token,TokenUser,buf.data(),count,&count))return false;
    LPWSTR sid=nullptr;
    if(!ConvertSidToStringSidW(reinterpret_cast<TOKEN_USER*>(buf.data())->User.Sid,&sid))return false;
    LocalBuffer user{sid},acl;
    std::wstring sddl=std::wstring(L"D:P(A;;GA;;;")+sid+L")";
    if(!ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl.c_str(),SDDL_REVISION_1,&acl.p,nullptr))return false;
    SECURITY_ATTRIBUTES security{sizeof(SECURITY_ATTRIBUTES),acl.p,FALSE};
    unsigned char nonce[16];
    if(BCryptGenRandom(nullptr,nonce,sizeof nonce,BCRYPT_USE_SYSTEM_PREFERRED_RNG)!=0)return false;
    auto name=std::wstring(L"\\\\.\\pipe\\AE2Claude.v1.")+std::to_wstring(GetCurrentProcessId());
    s.stop=CreateEventW(nullptr,TRUE,FALSE,nullptr);
    if(!s.stop)return false;
    try{
        const char* hex="0123456789abcdef";
        for(auto c:nonce){s.id+=hex[c>>4];s.id+=hex[c&15];}
        s.handler=handler;s.workers.reserve(maxWorkers);
        for(DWORD i=0;i<maxWorkers;++i){
            Handle h(CreateNamedPipeW(name.c_str(),PIPE_ACCESS_DUPLEX|FILE_FLAG_OVERLAPPED|
                (i?0:FILE_FLAG_FIRST_PIPE_INSTANCE),PIPE_TYPE_BYTE|PIPE_READMODE_BYTE|PIPE_WAIT|PIPE_REJECT_REMOTE_CLIENTS,
                maxWorkers,65536,65536,300,&security));
            if(h.h==INVALID_HANDLE_VALUE){stop();return false;}
            s.workers.emplace_back(worker,h.h);
            h.h=nullptr;
        }
        return true;
    }catch(...){stop();return false;}
}
}
