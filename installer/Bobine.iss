; Installeur Bobine (Inno Setup 6). Compilé par build.ps1 : le dossier build\dist\Bobine doit exister.
#define AppName "Bobine"
#define AppVersion "1.0.0"

[Setup]
AppId={{8E2B47C1-5D3A-4B9E-A6F0-1C7D2E9B4A58}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Viisp
DefaultDirName={code:DefaultDir}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=Output
OutputBaseFilename=Bobine-Setup-{#AppVersion}
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\Bobine.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "french"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "Créer un raccourci sur le bureau"

[Files]
Source: "..\build\dist\Bobine\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
; même identifiant que l'app (Viisp.Bobine) : un seul bouton dans la barre des tâches
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\Bobine.exe"; AppUserModelID: "Viisp.Bobine"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\Bobine.exe"; Tasks: desktopicon; AppUserModelID: "Viisp.Bobine"

[Run]
Filename: "{app}\Bobine.exe"; Description: "Lancer Bobine"; Flags: nowait postinstall skipifsilent
; mise à jour automatique (autoupdate.py) : l'installeur discret rouvre l'app une fois fini
Filename: "{app}\Bobine.exe"; Parameters: "{param:relaunch|}"; Flags: nowait; Check: IsUpdate

[Code]
// installer sur D (D:\Apps\<app>) quand ce disque existe, pour ne pas remplir C
function DefaultDir(Param: String): String;
begin
  if DirExists('D:\') then
    Result := 'D:\Apps\{#AppName}'
  else
    Result := ExpandConstant('{autopf}\{#AppName}');
end;

// /update=1 : installation lancée par l'app elle-même (mise à jour automatique)
function IsUpdate: Boolean;
begin
  Result := ExpandConstant('{param:update|0}') = '1';
end;
