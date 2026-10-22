#pragma once
#ifdef _WIN32
#include <Windows.h>
#include <cwchar>

// Match the embedding host only, including every 26.x/27.x window class.
inline HWND AE2ClaudeFindMainWindow()
{
    struct Search { DWORD pid; HWND window; } search{GetCurrentProcessId(), nullptr};
    EnumWindows([](HWND window, LPARAM data) -> BOOL {
        auto& state = *reinterpret_cast<Search*>(data);
        DWORD pid = 0;
        GetWindowThreadProcessId(window, &pid);
        if (pid != state.pid) return TRUE;
        wchar_t name[256]{};
        if (GetClassNameW(window, name, 256) &&
            std::wcsncmp(name, L"AE_CApplication_", 16) == 0) {
            state.window = window;
            return FALSE;
        }
        return TRUE;
    }, reinterpret_cast<LPARAM>(&search));
    return search.window;
}
#endif
