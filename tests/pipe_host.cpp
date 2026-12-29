// Offline Windows integration fixture using the production pipe server and an SDK stub.
#include "../src/PyShiftAE/CoreSDK/LocalPipe.h"
#include <iostream>
#include <thread>
#include <chrono>
#include <cstring>
#include <stdexcept>
#include <windows.h>
// Synthetic, opt-in, one-reader benchmark. Never linked into the plugin.
constexpr int planeBytes=960*540*4;
struct Mapping {
    HANDLE handle=nullptr; char* dest=nullptr;
    Mapping(){
        auto name=std::string("Local\\AE2Claude.test.")+LocalPipe::session();
        handle=CreateFileMappingA(INVALID_HANDLE_VALUE,nullptr,PAGE_READWRITE,0,16*planeBytes,name.c_str());
        if(!handle || GetLastError()==ERROR_ALREADY_EXISTS) return;
        dest=static_cast<char*>(MapViewOfFile(handle,FILE_MAP_WRITE,0,0,16*planeBytes));
    }
    ~Mapping(){if(dest)UnmapViewOfFile(dest);if(handle)CloseHandle(handle);}
};
LocalPipe::Reply example(const LocalPipe::Request& req){
    if(req.op==LocalPipe::Pixels){
        int32_t a[10];
        if(req.body.size()!=sizeof a+sizeof(double))throw std::invalid_argument("probe");
        std::memcpy(a,req.body.data(),sizeof a);
        if(a[0]!=1 || a[1]!=3 || a[2]!=0 || a[3]!=1 || (a[4]!=8 && a[4]!=16 && a[4]!=32))
            throw std::invalid_argument("probe parameters");
        return {"{\"ok\":true,\"width\":2,\"height\":1,\"depth\":"+std::to_string(a[4])+"}",
                {std::string(a[4],static_cast<char>(a[4]))}};
    }
    if(req.op==LocalPipe::Script && req.body=="mapped"){
        static Mapping mapping;
        if(!mapping.dest)throw std::runtime_error("mapping");
        for(int i=0;i<16;i++){
            std::string rgba(planeBytes,static_cast<char>(i));rgba.back()=static_cast<char>(255);
            std::memcpy(mapping.dest+i*planeBytes,rgba.data(),planeBytes);
        }
        return {"{\"ok\":true}",{}};
    }
    if(req.op==LocalPipe::Script){
        if(req.body=="sleep")std::this_thread::sleep_for(std::chrono::milliseconds(250));
        return {"{\"ok\":true,\"result\":\"42\"}",{}};
    }
    int32_t args[9];
    if(req.op!=LocalPipe::Frames || req.body.size()<sizeof args)throw std::invalid_argument("request");
    std::memcpy(args,req.body.data(),sizeof args);
    const int count=args[4];
    if(count<1 || count>16 || req.body.size()!=sizeof args+count*sizeof(double))throw std::invalid_argument("count");
    LocalPipe::Reply out{"{\"ok\":true,\"compId\":1,\"width\":960,\"height\":540,\"comp\":\"fixture\",\"frames\":[",{}};
    for(int i=0;i<count;++i){
        double t=0;std::memcpy(&t,req.body.data()+sizeof args+i*sizeof(double),sizeof t);
        if(i)out.json+=",";
        out.json+="{\"width\":960,\"height\":540,\"time\":"+std::to_string(t)+"}";
        out.planes.emplace_back(960*540*4,static_cast<char>(i));
        out.planes.back().back()=static_cast<char>(255);
    }
    out.json+="]}";return out;
}
int main(int argc, char** argv){
    if(!LocalPipe::start(example))return 2;
    if(argc==2)LocalPipe::registerHttp(std::stoi(argv[1]));
    std::cout<<GetCurrentProcessId()<<std::endl;
    std::string line;std::getline(std::cin,line);
    LocalPipe::stop();
    return 0;
}
