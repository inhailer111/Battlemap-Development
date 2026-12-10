; Inno Setup 6 script for InfinityGrid Tabletop Windows Installer
#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

[Setup]
AppId={{8F9E4A32-9C7B-4D15-92B4-7A2E6F4C1D01}
AppName=InfinityGrid Tabletop
AppVersion={#AppVersion}
AppPublisher=InfinityGrid Tabletop
DefaultDirName={autopf}\InfinityGrid Tabletop
DefaultGroupName=InfinityGrid Tabletop
AllowNoIcons=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=Output
OutputBaseFilename=InfinityGrid-Setup
SetupIconFile=packaging\infinitygrid.ico
UninstallDisplayIcon={app}\InfinityGrid.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\InfinityGrid\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\InfinityGrid Tabletop"; Filename: "{app}\InfinityGrid.exe"
Name: "{group}\{cm:UninstallProgram,InfinityGrid Tabletop}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\InfinityGrid Tabletop"; Filename: "{app}\InfinityGrid.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\InfinityGrid.exe"; Description: "{cm:LaunchProgram,InfinityGrid Tabletop}"; Flags: nowait postinstall skipifsilent
