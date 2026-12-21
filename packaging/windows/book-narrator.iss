; Book Narrator - Windows installer for the DESKTOP APP.
;
; Build it with packaging/windows/build-installer.ps1, which runs the Flutter
; release build first and then this. Output: packaging/windows/out/.
;
; WHAT THIS INSTALLS, and what it deliberately does not
; -----------------------------------------------------
; The desktop app is a user interface over the engine's HTTP API on
; 127.0.0.1:8765. It is about 30 MB and installs cleanly.
;
; The ENGINE is not in here, and cannot sensibly be. It is a Python stack
; with three separate virtualenvs - the engine's own, .venv-pocket and
; .venv-cbmaster - because Kokoro, Pocket TTS and Chatterbox Nano cannot
; share a numpy. Together with the models they come to several gigabytes.
; Freezing that into a Setup.exe is its own project, so the engine still
; runs from the repository: `start-engine.cmd` in the repository root.
;
; So the installer says so on the last page rather than leaving you with an
; app that opens and reports it cannot reach anything.

#define AppName "Book Narrator"
#define AppVersion "1.0.0"
#define AppPublisher "lekan"
#define AppExeName "book_narrator.exe"
; Relative to this .iss file.
#define BuildDir "..\..\app\build\windows\x64\runner\Release"
#define IconFile "..\..\app\windows\runner\resources\app_icon.ico"

[Setup]
; A fixed GUID, never regenerated: it is how Windows recognises an upgrade
; of this app rather than a second copy of it.
AppId={{7C1F3A64-2B8E-4D5A-9E3C-6F0A1B2D4E88}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Per-user by default so no admin prompt is needed; `lowest` keeps it that
; way and puts it under %LOCALAPPDATA%\Programs.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=out
OutputBaseFilename=BookNarrator-{#AppVersion}-Setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Shown on the welcome page, so the engine caveat is read BEFORE installing
; rather than discovered afterwards.
AppComments=Desktop app for Book Narrator. The processing engine runs separately.

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
; The whole Release folder. A Flutter Windows app is the exe PLUS
; flutter_windows.dll, the plugin DLLs and data\ (which holds icudtl.dat and
; the Dart snapshot) - the exe alone does not start, which is exactly why
; copying book_narrator.exe out of the build folder never worked.
Source: "{#BuildDir}\{#AppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#BuildDir}\*.dll"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#BuildDir}\data\*"; DestDir: "{app}\data"; Flags: ignoreversion recursesubdirs createallsubdirs
; Present for native assets builds; skipped without complaint when absent.
Source: "{#BuildDir}\native_assets.json"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Open {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
    WizardForm.FinishedLabel.Caption :=
      'Book Narrator is installed.' + #13#10 + #13#10 +
      'The app is the interface only. Before it can do anything, start the ' +
      'processing engine by running start-engine.cmd in the Book Narrator ' +
      'repository. Until the engine is running the app will say it cannot ' +
      'reach it, which is honest rather than broken.' + #13#10 + #13#10 +
      'The engine is not bundled because it is a multi-gigabyte Python ' +
      'stack with three separate virtualenvs.';
end;
