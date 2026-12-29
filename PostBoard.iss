; Per-user installer. Run it again to update: it stops PostBoard, replaces it
; and starts it again. Match history lives elsewhere and is never touched.
; Build with build_windows.py, which passes AppVersion.
#ifndef AppVersion
  #error Pass /DAppVersion=X.Y.Z
#endif

[Setup]
AppId={{6E0D0F0B-6C0E-4B53-9A55-2C1B1D0C7A41}
AppName=PostBoard
AppVersion={#AppVersion}
AppVerName=PostBoard {#AppVersion}
AppPublisher=nodnallquick
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\PostBoard
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=no
OutputDir=dist
OutputBaseFilename=PostBoard-Setup
SetupIconFile=PostBoard.ico
UninstallDisplayIcon={app}\PostBoard.exe
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "Add a desktop shortcut"; Flags: unchecked

[Files]
Source: "dist\PostBoard.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\PostBoard"; Filename: "{app}\PostBoard.exe"
Name: "{userdesktop}\PostBoard"; Filename: "{app}\PostBoard.exe"; Tasks: desktopicon

[Registry]
; The app's own Settings switch creates this. Only clean it up on uninstall.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "PostBoard"; Flags: dontcreatekey uninsdeletevalue

[Run]
; A quiet update restarts quietly, and only if PostBoard was running.
Filename: "{app}\PostBoard.exe"; Parameters: "--silent"; Flags: nowait; Check: QuietRestart
; The old browser tab stops working after an update, so open a fresh one.
Filename: "{app}\PostBoard.exe"; Flags: nowait skipifsilent; Check: WasRunning
Filename: "{app}\PostBoard.exe"; Description: "Open PostBoard"; Flags: nowait postinstall skipifsilent; Check: WasNotRunning

[Code]
const
  TokenMark = '"X-Lantern": "';

var
  Running: Boolean;

function WasRunning: Boolean;
begin
  Result := Running;
end;

function WasNotRunning: Boolean;
begin
  Result := not Running;
end;

function QuietRestart: Boolean;
begin
  Result := Running and WizardSilent;
end;

function Request(Verb, Path, Token: String; var Reply: String): Boolean;
var
  Http: Variant;
  Port, Base: String;
begin
  Result := False;
  Port := GetEnv('LANTERN_PORT');
  if Port = '' then
    Port := '8765';
  Base := 'http://127.0.0.1:' + Port;
  try
    Http := CreateOleObject('WinHttp.WinHttpRequest.5.1');
    Http.SetProxy(1);
    Http.SetTimeouts(3000, 3000, 5000, 5000);
    Http.Open(Verb, Base + Path, False);
    if Token <> '' then
    begin
      Http.SetRequestHeader('Origin', Base);
      Http.SetRequestHeader('X-Lantern', Token);
      Http.SetRequestHeader('Content-Type', 'application/json');
      Http.Send('{}');
    end
    else
      Http.Send('');
    Reply := Http.ResponseText;
    Result := True;
  except
    Log('No answer from ' + Base + Path + ': ' + GetExceptionMessage);
  end;
end;

function ProcessCount: Integer;
var
  Locator, Service, Found: Variant;
begin
  Result := 0;
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\CIMV2');
    Found := Service.ExecQuery('SELECT ProcessId FROM Win32_Process WHERE Name = "PostBoard.exe"');
    Result := Found.Count;
  except
    Log('Could not list processes: ' + GetExceptionMessage);
  end;
end;

function Replaceable(FileName: String): Boolean;
var
  Stream: TFileStream;
begin
  Result := not FileExists(FileName);
  if Result then
    Exit;
  try
    Stream := TFileStream.Create(FileName, fmOpenReadWrite or fmShareExclusive);
    Stream.Free;
    Result := True;
  except
    Log('Still in use: ' + FileName);
  end;
end;

function StopPostBoard: Boolean;
var
  Page, Reply: String;
  I, Mark, Code: Integer;
begin
  Running := ProcessCount > 0;
  { Ask first, so a match being saved is never cut off. Older versions could
    share the port, so repeat until nothing answers. }
  for I := 1 to 20 do
  begin
    if not Request('GET', '/', '', Page) then
      Break;
    Mark := Pos(TokenMark, Page);
    if Mark = 0 then
      Break; { Some other program is using the port. }
    Running := True;
    Request('POST', '/stop', Copy(Page, Mark + Length(TokenMark), 48), Reply);
    Sleep(500);
  end;
  for I := 1 to 30 do
  begin
    if ProcessCount = 0 then
      Break;
    Sleep(500);
  end;
  if ProcessCount > 0 then
  begin
    Log('PostBoard did not close when asked. Ending it.');
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM PostBoard.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
    Sleep(1000);
  end;
  for I := 1 to 10 do
  begin
    Result := Replaceable(ExpandConstant('{app}\PostBoard.exe'));
    if Result then
      Break;
    Sleep(500);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if not StopPostBoard then
    Result := 'PostBoard is still running and could not be closed. Choose Settings & sharing > Stop tracker in PostBoard, then run this installer again.';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    StopPostBoard;
end;
