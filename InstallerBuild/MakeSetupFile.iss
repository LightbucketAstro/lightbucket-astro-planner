; Keep AppVer in step with __version__ in AstroPlanner.py.
#define AppVer "2.5.0"

[Setup]
AppName=Lightbucket Astro Planner
AppVersion={#AppVer}
AppPublisher=Lightbucket Astro [Gerald Walters]
DefaultDirName={localappdata}\Programs\LightbucketAstroPlanner
DefaultGroupName=Lightbucket Astro Planner
OutputDir=installer
OutputBaseFilename=LightbucketAstroPlanner-{#AppVer}-setup
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
SetupIconFile=..\logo.ico
WizardStyle=modern

[Files]
Source: "dist\AstroPlanner\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Lightbucket Astro Planner"; Filename: "{app}\AstroPlanner.exe"
Name: "{autodesktop}\Lightbucket Astro Planner"; Filename: "{app}\AstroPlanner.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked
