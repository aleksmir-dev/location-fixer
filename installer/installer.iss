; Inno Setup script для Location Fixer (Qt/PySide6-сборка).
;
; Собирает установщик из готовой сборки PyInstaller (dist\location-fixer).
; Запуск:
;   ISCC /DAppVersion=1.0.0 /DSourceDir="..\dist\location-fixer" installer\installer.iss
;
; Результат: dist\LocationFixer-Setup-<версия>.exe

#ifndef AppVersion
  #define AppVersion "1.0.0"
#endif

#ifndef SourceDir
  #define SourceDir "..\dist\location-fixer"
#endif

#define AppName "Location Fixer"
#define AppPublisher "Aleks"
#define AppExeName "location-fixer.exe"

[Setup]
; Уникальный идентификатор приложения; НЕ менять между версиями
AppId={{3B9F1C2E-6D4A-4F8B-B2E7-9A1C5D8E3F70}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
OutputBaseFilename=LocationFixer-Setup-{#AppVersion}
OutputDir=..\dist
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Обычный пользователь может ставить без прав администратора в свою папку
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#AppExeName}
SetupIconFile=..\assets\icon.ico
; Мин. ОС — Windows 10 (утилита для Windows 10)
MinVersion=10.0

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
