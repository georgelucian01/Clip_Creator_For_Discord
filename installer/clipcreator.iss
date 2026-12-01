; Clip Creator - Inno Setup 6 installer script.
;
; Build:
;   1. .venv\Scripts\pyinstaller clip_creator.spec --clean --noconfirm
;   2. iscc installer\clipcreator.iss
;      (optionally: iscc /DMyAppVersion=5.3.0 installer\clipcreator.iss)
;
; Output: dist\installer\ClipCreator-<version>-setup.exe
;
; Per-user install: %LOCALAPPDATA%\ClipCreator, no admin prompt. If a
; ffmpeg\ folder sits next to this repo when the installer is compiled, the
; installer offers to copy it into {app}\ffmpeg as a checked component.

#ifndef MyAppVersion
  ; Keep in sync with APP_VERSION in app.py when not passed on the command line.
  #define MyAppVersion "5.2.0"
#endif

#define MyAppName "Clip Creator"
#define MyAppPublisher "georgelucian01"
#define MyAppURL "https://github.com/georgelucian01/Clip_Creator_For_Discord"
#define MyAppExeName "ClipCreator.exe"
#define BundleFFmpeg DirExists(AddBackslash(SourcePath) + "..\ffmpeg")

[Setup]
AppId={{7C0B3B7E-9E1A-4F6C-9B2D-3A5E8C1D4F20}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}/releases
DefaultDirName={localappdata}\ClipCreator
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist\installer
OutputBaseFilename=ClipCreator-{#MyAppVersion}-setup
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
#if BundleFFmpeg
Name: "ffmpeg"; Description: "Bundled FFmpeg (required to encode; uncheck only if FFmpeg is already installed)"; GroupDescription: "Components:"
#endif

[Files]
Source: "..\dist\ClipCreator.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
#if BundleFFmpeg
; The bundled GPL FFmpeg build keeps its own LICENSE/COPYING files inside the
; copied folder; do not strip them - see README "Bundled FFmpeg".
Source: "..\ffmpeg\*"; DestDir: "{app}\ffmpeg"; Tasks: ffmpeg; Flags: ignoreversion recursesubdirs createallsubdirs
#endif

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch Clip Creator"; Flags: nowait postinstall skipifsilent
