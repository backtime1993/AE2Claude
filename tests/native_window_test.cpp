#include "../src/PyShiftAE/CoreSDK/NativeWindow.h"
#include <cassert>
#include <initializer_list>

int main()
{
    // This executable is not AE: discovery must not pick another running AE.
    assert(AE2ClaudeFindMainWindow() == nullptr);
    for (const wchar_t* name : {L"AE_CApplication_26.0", L"AE_CApplication_26.1",
                              L"AE_CApplication_26.6", L"AE_CApplication_27.0"}) {
        WNDCLASSW cls{};
        cls.lpfnWndProc = DefWindowProcW;
        cls.hInstance = GetModuleHandleW(nullptr);
        cls.lpszClassName = name;
        assert(RegisterClassW(&cls));
        HWND window = CreateWindowW(name, L"AE2Claude test", WS_OVERLAPPED,
                                    0, 0, 10, 10, nullptr, nullptr, cls.hInstance, nullptr);
        assert(window);
        assert(AE2ClaudeFindMainWindow() == window);
        DestroyWindow(window);
        UnregisterClassW(name, cls.hInstance);
    }
    assert(AE2ClaudeFindMainWindow() == nullptr);
}
