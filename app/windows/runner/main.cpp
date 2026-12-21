#include <flutter/dart_project.h>
#include <flutter/flutter_view_controller.h>
#include <windows.h>

#include <algorithm>

#include "flutter_window.h"
#include "utils.h"

int APIENTRY wWinMain(_In_ HINSTANCE instance, _In_opt_ HINSTANCE prev,
                      _In_ wchar_t *command_line, _In_ int show_command) {
  // Attach to console when present (e.g., 'flutter run') or create a
  // new console when running with a debugger.
  if (!::AttachConsole(ATTACH_PARENT_PROCESS) && ::IsDebuggerPresent()) {
    CreateAndAttachConsole();
  }

  // Initialize COM, so that it is available for use in the library and/or
  // plugins.
  ::CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);

  flutter::DartProject project(L"data");

  std::vector<std::string> command_line_arguments =
      GetCommandLineArguments();

  project.set_dart_entrypoint_arguments(std::move(command_line_arguments));

  FlutterWindow window(project);
  Win32Window::Point origin(10, 10);

  // Win32Window::Size is in LOGICAL pixels and is multiplied by the display
  // scaling before the window is created. On a 1280x720 screen at 150% that
  // leaves only 853x480 logical to play with, so Flutter's own default of
  // 1280x720 asks for a 1920x1080 physical window on a 720p laptop — the
  // content then lays out wider than the screen and the right-hand side of
  // every page is simply unreachable.
  //
  // So: ask for a comfortable size, then clamp it to what actually fits.
  const UINT dpi = ::GetDpiForSystem();
  const double scale = dpi / 96.0;
  RECT work{};
  ::SystemParametersInfoW(SPI_GETWORKAREA, 0, &work, 0);
  const int work_w = static_cast<int>((work.right - work.left) / scale);
  const int work_h = static_cast<int>((work.bottom - work.top) / scale);

  Win32Window::Size size(
      (std::min)(1180, work_w > 40 ? work_w - 20 : 1180),
      (std::min)(760, work_h > 40 ? work_h - 20 : 760));
  // The product name, not the Dart package name. This is what the taskbar,
  // Alt-Tab and the window title show.
  if (!window.Create(L"Book Narrator", origin, size)) {
    return EXIT_FAILURE;
  }
  window.SetQuitOnClose(true);

  ::MSG msg;
  while (::GetMessage(&msg, nullptr, 0, 0)) {
    ::TranslateMessage(&msg);
    ::DispatchMessage(&msg);
  }

  ::CoUninitialize();
  return EXIT_SUCCESS;
}
