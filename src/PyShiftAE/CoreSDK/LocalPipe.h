#pragma once
// Windows local transport, independent of Python and of the AE SDK.
#include <cstdint>
#include <string>
#include <vector>

namespace LocalPipe {
enum Op : uint32_t { Health=0, Script=1, Frames=2, SaveCopy=3, Pixels=4 };
struct Request {
    Op op;
    uint32_t timeout;
    std::string body;
};
struct Reply {
    std::string json;
    std::vector<std::string> planes;
};
using Handler = Reply (*)(const Request&);
bool start(Handler);
void stop();
bool acquire();
bool busy();
void release();
std::string session();
void registerHttp(int port);
Reply sdkRequest(const Request&);
}
