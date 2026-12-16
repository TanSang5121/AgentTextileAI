[Setup]
AppName=Tro Ly Ngoc Anh
AppVersion=1.0.0
AppPublisher=TextileAI
DefaultDirName={localappdata}\Programs\TextileAI
DefaultGroupName=Tro Ly AI Det May
PrivilegesRequired=lowest
OutputDir=dist_installer
OutputBaseFilename=Setup_TextileAI_v1.0.0
Compression=lzma2
SolidCompression=yes

[Files]
; Installe UNIQUEMENT le code compilé (app), JAMAIS client_data
Source: "dist\TextileAI\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Dirs]
; Crée les dossiers de travail du patron s'ils n'existent pas, sans jamais les supprimer à la désinstallation
Name: "{userdocs}\TextileAI_Data\Documents\Documentation"; Flags: uninsneveruninstall
Name: "{userdocs}\TextileAI_Data\Documents\Textile"; Flags: uninsneveruninstall
Name: "{userdocs}\TextileAI_Data\Documents\Sales"; Flags: uninsneveruninstall
Name: "{userdocs}\TextileAI_Data\Documents\Production"; Flags: uninsneveruninstall
Name: "{userdocs}\TextileAI_Data\Documents\Management"; Flags: uninsneveruninstall

[Icons]
; Raccourci Menu Démarrer + Raccourci Bureau double-clic
Name: "{group}\Tro Ly AI Det May"; Filename: "{app}\TextileAI.exe"
Name: "{userdesktop}\Tro Ly AI Det May"; Filename: "{app}\TextileAI.exe"

[Run]
Filename: "{app}\TextileAI.exe"; Description: "Lancer Tro Ly AI Det May"; Flags: nowait postinstall skipifsilent