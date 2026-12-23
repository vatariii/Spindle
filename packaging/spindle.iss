; Spindle's installer (Inno Setup 6.3 or later). tools/build_candidate.py compiles it and gives:
;   AppVersion, AppVersionNumeric, BuildSha   what is being installed
;   AppTree                                   the packaged folder, the same files as in the zip
;   Signed                                    only with a signing script (Sign Tool "spindlesign")
;
; For one Windows user, without administrator rights, into %LOCALAPPDATA%\Programs\Spindle.
; The streamer's profile is another folder, %LOCALAPPDATA%\Spindle. Setup and the uninstaller never read,
; change or remove it, and saved sign-ins stay in Windows Credential Manager.

#ifndef AppVersion
  #error Build with tools/build_candidate.py, which gives AppVersion, AppVersionNumeric, BuildSha and AppTree.
#endif
#if Ver < EncodeVer(6, 3, 0)
  #error Inno Setup 6.3 or later is needed.
#endif

[Setup]
; Never change AppId: Windows and later versions of Setup know an installed Spindle by it.
AppId={{AE6C33BE-1557-4ECC-929B-7BC2C5D86D1A}
AppName=Spindle
AppVersion={#AppVersion}
AppVerName=Spindle {#AppVersion}
AppPublisher=Vatari
AppPublisherURL=https://github.com/vatariii/Spindle
AppSupportURL=https://github.com/vatariii/Spindle
AppComments=Build {#BuildSha}
VersionInfoVersion={#AppVersionNumeric}
VersionInfoTextVersion={#AppVersion}
VersionInfoProductTextVersion={#AppVersion}
VersionInfoDescription=Spindle Setup
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\Spindle
DisableDirPage=yes
DisableProgramGroupPage=yes
AlwaysShowDirOnReadyPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 10 version 1809, the oldest this Qt runs on.
MinVersion=10.0.17763
; Spindle holds this mutex while it is open (spindle/running_mutex.py). Setup asks and waits; it
; never closes Spindle itself.
AppMutex=Vatari.Spindle.running
SetupMutex=Vatari.Spindle.setup
CloseApplications=no
RestartApplications=no
SetupIconFile={#AppTree}\_internal\spindle\assets\brand\spindle.ico
UninstallDisplayIcon={app}\Spindle.exe
UninstallDisplayName=Spindle
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
#ifdef Signed
SignTool=spindlesign
SignedUninstaller=yes
#endif

[Messages]
SetupAppRunningError=%1 is open.%n%nRight-click the Spindle icon near the clock and choose Quit Spindle, then click OK to try again. Setup never closes Spindle for you.%n%nClick Cancel to stop. Nothing has been changed.
UninstallAppRunningError=%1 is open.%n%nRight-click the Spindle icon near the clock and choose Quit Spindle, then click OK to try again.%n%nClick Cancel to keep Spindle installed.
ConfirmUninstall=Remove %1 from this computer?%n%nYour settings, request history, backups, exported files and saved sign-ins are kept.

[Files]
; The list of packaged files comes last, on its own. If Setup is stopped while it copies, the older
; version's list is then still there, and the next Setup knows which files to remove.
Source: "{#AppTree}\*"; Excludes: "\packaged-files.txt"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs
Source: "{#AppTree}\packaged-files.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\Spindle"; Filename: "{app}\Spindle.exe"; WorkingDir: "{app}"; AppUserModelID: "Vatari.Spindle"

[Run]
Filename: "{app}\Spindle.exe"; Description: "Open Spindle"; Flags: nowait postinstall skipifsilent unchecked

[Code]
const
  RunningMutex = 'Vatari.Spindle.running';
  // Written by the build: one line for each packaged file, its SHA-256, two spaces and its path.
  FileList = 'packaged-files.txt';
  LinkAttribute = $400;    // FILE_ATTRIBUTE_REPARSE_POINT: junctions and symbolic links

var
  OlderFiles: TArrayOfString;
  HadOlderFiles: Boolean;

function IsLink(const Path: String): Boolean;
var
  Found: TFindRec;
begin
  Result := False;
  if FindFirst(Path, Found) then
  begin
    Result := (Found.Attributes and LinkAttribute) <> 0;
    FindClose(Found);
  end;
end;

// The path a line of the list records, or '' for anything but a plain path inside the app folder.
function RecordedPath(const Line: String): String;
var
  Name: String;
begin
  Result := '';
  if (Length(Line) < 67) or (Copy(Line, 65, 2) <> '  ') then
    Exit;
  Name := Copy(Line, 67, Length(Line));
  StringChangeEx(Name, '/', '\', True);
  if (Name[1] = '\') or (Pos('..', Name) > 0) or (Pos(':', Name) > 0) or (Pos('\\', Name) > 0) or
     (Pos('*', Name) > 0) or (Pos('?', Name) > 0) then
    Exit;
  Result := Name;
end;

// The first folder on the way to a file in the app folder that is a link to somewhere else, or ''.
function LinkOnTheWay(const App, Name: String): String;
var
  I: Integer;
begin
  Result := '';
  if IsLink(App) then
  begin
    Result := App;
    Exit;
  end;
  for I := 1 to Length(Name) do
    if (Name[I] = '\') and IsLink(App + '\' + Copy(Name, 1, I - 1)) then
    begin
      Result := App + '\' + Copy(Name, 1, I - 1);
      Exit;
    end;
end;

function ReadFileList(const App: String; var Lines: TArrayOfString): Boolean;
begin
  Result := FileExists(App + '\' + FileList) and LoadStringsFromFile(App + '\' + FileList, Lines);
end;

function LinkedFolder(const App: String): String;
var
  Lines: TArrayOfString;
  I: Integer;
begin
  Result := LinkOnTheWay(App, '_internal\');
  if (Result = '') and ReadFileList(App, Lines) then
    for I := 0 to GetArrayLength(Lines) - 1 do
    begin
      Result := LinkOnTheWay(App, RecordedPath(Lines[I]));
      if Result <> '' then
        Exit;
    end;
end;

function LinkedFolderMessage(const Folder: String): String;
begin
  Result := 'This folder is a link to another place:' + #13#10 + Folder + #13#10#13#10 +
    'Files there may not be Spindle''s, so nothing was changed. Remove the link, then try again.';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  App, Profile, Linked: String;
begin
  Result := '';
  App := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  Profile := ExpandConstant('{localappdata}\Spindle');
  if CompareText(Copy(App + '\', 1, Length(Profile) + 1), Profile + '\') = 0 then
  begin
    Result := 'Your Spindle settings and request history are in that folder. Install Spindle somewhere else.';
    Exit;
  end;
  Linked := LinkedFolder(App);
  if Linked <> '' then
  begin
    Result := LinkedFolderMessage(Linked);
    Exit;
  end;
  // Checked again here: Spindle may have been opened since Setup started.
  while CheckForMutexes(RunningMutex) do
    if SuppressibleMsgBox('Spindle is open.' + #13#10#13#10 + 'Right-click the Spindle icon near the clock and ' +
       'choose Quit Spindle, then click Retry.', mbError, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY then
    begin
      Result := 'Spindle is open, so nothing was changed. Quit Spindle, then run Setup again.';
      Exit;
    end;
  HadOlderFiles := ReadFileList(App, OlderFiles);
end;

// Files the older version recorded and this one does not have. Only a file that is still exactly the
// recorded one goes; anything else in the folder stays.
procedure RemoveOlderFiles;
var
  App, Current, Name, Path, Folder: String;
  Lines: TArrayOfString;
  I: Integer;
begin
  App := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  if not HadOlderFiles or not ReadFileList(App, Lines) then
    Exit;
  Current := '|';
  for I := 0 to GetArrayLength(Lines) - 1 do
    Current := Current + Lowercase(RecordedPath(Lines[I])) + '|';
  for I := 0 to GetArrayLength(OlderFiles) - 1 do
  begin
    Name := RecordedPath(OlderFiles[I]);
    Path := App + '\' + Name;
    if (Name <> '') and (Pos('|' + Lowercase(Name) + '|', Current) = 0) and FileExists(Path) and
       (LinkOnTheWay(App, Name) = '') and not IsLink(Path) then
      if CompareText(GetSHA256OfFile(Path), Copy(OlderFiles[I], 1, 64)) = 0 then
        if DeleteFile(Path) then
        begin
          Log('Removed a file of the older version: ' + Name);
          Folder := ExtractFileDir(Path);
          // RemoveDir refuses a folder that still holds anything.
          while (Length(Folder) > Length(App)) and RemoveDir(Folder) do
            Folder := ExtractFileDir(Folder);
        end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    RemoveOlderFiles;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo,
  MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := MemoDirInfo + NewLine + NewLine + 'Version:' + NewLine + Space + '{#AppVersion}' + NewLine + NewLine;
#ifndef Signed
  Result := Result + 'This installer is not code-signed:' + NewLine + Space +
    'Windows may warn you about it. To check it, compare its' + NewLine + Space +
    'SHA-256 with SHA256SUMS.txt from the Spindle release page.' + NewLine + NewLine;
#endif
  Result := Result + 'Your settings and request history are kept.';
end;

function InitializeUninstall(): Boolean;
var
  Linked: String;
begin
  Linked := LinkedFolder(RemoveBackslashUnlessRoot(ExpandConstant('{app}')));
  Result := Linked = '';
  if not Result then
    SuppressibleMsgBox(LinkedFolderMessage(Linked), mbError, MB_OK, IDOK);
end;
