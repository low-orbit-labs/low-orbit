; One app's installer. build.py compiles it with Inno Setup and defines App, Command, Title and Version.

[Setup]
AppId=low-orbit-{#App}
AppName={#Title}
AppVersion={#Version}
; Installs per user, in the user's own Programs folder, so it needs no administrator rights.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#Title}
DisableDirPage=yes
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=..\build\{#App}.ico
UninstallDisplayIcon={app}\{#Command}.exe
OutputDir=..\build
OutputBaseFilename=install-{#Command}
WizardStyle=modern
SolidCompression=yes

[InstallDelete]
; Deletes the earlier version first, so files this one no longer has don't stay behind.
Type: filesandordirs; Name: "{app}"

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "..\build\{#App}.dist\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#Title}"; Filename: "{app}\{#Command}.exe"
Name: "{autodesktop}\{#Title}"; Filename: "{app}\{#Command}.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\{#Command}.exe"; Description: "{cm:LaunchProgram,{#Title}}"; Flags: nowait postinstall skipifsilent
; An update the app downloaded installs silently, then opens the app again.
Filename: "{app}\{#Command}.exe"; Flags: nowait; Check: WizardSilent

#if App != "chat"
[Code]
// The app's shell is Git for Windows' bash. This looks for it where shell.default() does.
function InitializeSetup(): Boolean;
var
  Git: String;
begin
  Git := FileSearch('git.exe', GetEnv('PATH'));
  Result := ((Git <> '') and FileExists(ExtractFileDir(ExtractFileDir(Git)) + '\bin\bash.exe'))
    or FileExists(ExpandConstant('{commonpf64}\Git\bin\bash.exe'))
    or FileExists(ExpandConstant('{commonpf32}\Git\bin\bash.exe'))
    or FileExists(ExpandConstant('{localappdata}\Programs\Git\bin\bash.exe'));
  if not Result then
    Result := SuppressibleMsgBox('{#Title} needs Git for Windows, which is not installed. Install it anyway?',
      mbConfirmation, MB_YESNO, IDYES) = IDYES;
end;
#endif
