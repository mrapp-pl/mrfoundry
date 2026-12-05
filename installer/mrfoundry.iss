; Inno Setup 6 script: Windows setup .exe for the PyInstaller onedir build.
; See installer/README.md. Build from the repository root, after PyInstaller:
;     iscc /DAppVersion=0.0.0 installer\mrfoundry.iss
; Input:  dist\mrfoundry\ (PyInstaller --onedir output)
; Output: dist\installer\mrfoundry-cast-design-<version>-setup.exe

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\mrfoundry"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist\installer"
#endif

#define AppName "mrFOUNDRY Cast Design"
#define AppPublisher "mrapp"
#define AppExeName "mrfoundry.exe"

[Setup]
; AppId identifies the product for upgrades and uninstall; never change it.
AppId={{9EDE1AB1-7F25-46F4-99B4-D0934C815D3D}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Per-user install by default (no administrator rights); the user may choose all users.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename=mrfoundry-cast-design-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#AppExeName}
; Tells Explorer to refresh its file-type links after the .mrcast association is written.
ChangesAssociations=yes
ShowLanguageDialog=auto

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "pl"; MessagesFile: "compiler:Languages\Polish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Processed as the first step of an installation, so an upgrade does not leave files of the
; previous version (renamed or removed libraries) in the bundle. Only _internal is removed;
; the install folder itself may hold files of the user.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Registry]
; File association for .mrcast projects. HKA is HKLM in administrative install mode and
; HKCU otherwise, so the default per-user install needs no administrator rights. Under
; Software\Classes, as the Inno Setup help advises instead of HKCR. Explorer then runs
; "mrfoundry.exe <file>", which opens the project (mrfoundry.app.main).
; Entries 2-6 follow the "Creating File Associations" entry of the Inno Setup FAQ
; (https://jrsoftware.org/isfaq.php); the first one, the default value of the extension,
; makes the app the handler unless the user chose another one.
Root: HKA; Subkey: "Software\Classes\.mrcast"; ValueType: string; ValueName: ""; ValueData: "mrFOUNDRY.Project"; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\.mrcast\OpenWithProgids"; ValueType: string; ValueName: "mrFOUNDRY.Project"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\mrFOUNDRY.Project"; ValueType: string; ValueName: ""; ValueData: "mrFOUNDRY project"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\mrFOUNDRY.Project\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExeName},0"
Root: HKA; Subkey: "Software\Classes\mrFOUNDRY.Project\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExeName}"" ""%1"""
Root: HKA; Subkey: "Software\Classes\Applications\{#AppExeName}\SupportedTypes"; ValueType: string; ValueName: ".mrcast"; ValueData: ""

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
