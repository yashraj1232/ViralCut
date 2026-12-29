; Aftercut Pro Inno Setup Installer Script
; Produces: dist\installer\Aftercut-Pro-Setup.exe

#define MyAppName "Aftercut Pro"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Aftercut Studio"
#define MyAppExeName "AftercutPro.exe"
#define MyAppArgs "--open"

[Setup]
AppId={{8F93A4C2-7C1D-4B5E-9A2F-AFTERCUTPRO01}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
OutputDir=dist\installer
OutputBaseFilename=Aftercut-Pro-Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\AftercutPro\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: "{#MyAppArgs}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Parameters: "{#MyAppArgs}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Parameters: "{#MyAppArgs}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
