; Inno Setup script for TinyASR Dictation (Windows x64).
; Build: scripts\build_installer.ps1  (or: ISCC.exe /DAppVersion=1.1.0 installer\TinyASRDictation.iss)
; Input: the PyInstaller one-folder build in dist\TinyASRDictation (from scripts\build_windows.ps1).

#ifndef AppVersion
  #define AppVersion "1.1.0"
#endif
#define AppName "TinyASR Dictation"
#define AppExe "TinyASRDictation.exe"
#define SrcDir "..\dist\TinyASRDictation"

[Setup]
AppId={{6F3C2B1E-7D4A-4C8E-9B2F-5A1D0E7C3B94}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=TinyASR Dictation contributors
AppPublisherURL=https://github.com/dkaraush/tinyasr
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} Setup
; Per-user install by default (no administrator rights); the user may choose "all users" instead.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=TinyASRDictation-Setup-{#AppVersion}-x64
SetupIconFile=..\build\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
; Close a running copy before installing / uninstalling (the app creates this mutex).
AppMutex=TinyASRDictationRunning
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "autostart"; Description: "Start TinyASR Dictation when I sign in to Windows"; GroupDescription: "Startup:"
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
; Keep the app's own "Start with Windows" setting in sync with the installer choice.
Filename: "{app}\{#AppExe}"; Parameters: "--autostart on"; Tasks: autostart; Flags: runhidden waituntilterminated
Filename: "{app}\{#AppExe}"; Parameters: "--autostart off"; Tasks: not autostart; Flags: runhidden waituntilterminated
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\{#AppExe}"; Parameters: "--autostart off"; Flags: runhidden waituntilterminated; RunOnceId: "DisableAutostart"

[Registry]
; Safety net: remove the autostart entry on uninstall even if the app could not run.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "TinyASRDictation"; Flags: uninsdeletevalue dontcreatekey

[Code]
// Offer to delete settings, logs and downloaded models (%LOCALAPPDATA%\TinyASRDictation) on uninstall.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: string;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{localappdata}\TinyASRDictation');
    if DirExists(DataDir) and not UninstallSilent then
      if MsgBox('Also delete your TinyASR Dictation settings, logs and downloaded models?' #13#10 + DataDir,
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
