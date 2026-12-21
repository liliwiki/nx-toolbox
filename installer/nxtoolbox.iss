; NS 工具箱的安装程序（Inno Setup 7）。不要直接编译，用 build.py：它先打好程序文件夹，再把版本号和路径传进来。
;
; - 只装给当前用户（HKCU、用户自己的桌面和开始菜单），不需要管理员权限。
; - 在线更新：工具箱带 /VERYSILENT /NXUPDATE /DIR=<安装目录> 运行它，不显示界面，装完自动打开工具箱。
;   2.0.0-preview.2 及更早的版本用的是 --install-to <安装目录>：没法换成静默方式（安装开始前不能重新运行自己），
;   就自动跳过所有页面，只显示安装进度，装完自动打开工具箱。
; - 以前的安装程序（自己写的那一版）登记在 Uninstall\NXToolbox，装到同一个位置时接着用那个位置，装好后删掉旧登记。
; - 装完逐个核对 _internal\files.txt 里的文件。刚装上就不见了的，多半是被杀毒软件删了，告诉用户怎么办。

#ifndef AppVersion
  #error 请用 build.py 打包，它会传入 AppVersion、SourceDir 等参数
#endif

#define AppName "NS 工具箱"
#define ExeName "NXToolbox.exe"
; 下面三个名字和 nxhost/install.py 里的一致，tests/host/test_structure.py 会核对
#define InnoId "NXToolbox"
#define RunningMutex "NXToolboxRunning"
#define OldUninstallKey "Software\Microsoft\Windows\CurrentVersion\Uninstall\NXToolbox"
#define InnoUninstallKey "Software\Microsoft\Windows\CurrentVersion\Uninstall\NXToolbox_is1"

[Setup]
AppId={#InnoId}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=LiliWiki
VersionInfoVersion={#VersionNumeric}
VersionInfoProductName=nx-toolbox
VersionInfoProductTextVersion={#AppVersion}
VersionInfoDescription=NS 工具箱安装程序
VersionInfoCompany=Lili
VersionInfoCopyright=Copyright (c) 2026 Lili
PrivilegesRequired=lowest
DefaultDirName={code:DefaultDir}
AppendDefaultDirName=yes
UsePreviousAppDir=yes
UsePreviousTasks=yes
DisableDirPage=auto
DisableProgramGroupPage=yes
DirExistsWarning=no
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#ExeName}
SetupIconFile={#IconFile}
OutputDir={#OutputDir}
OutputBaseFilename={#OutputBase}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
#ifdef X64
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
#endif

[Languages]
Name: "chs"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Messages]
ErrorCreatingTemp=往安装位置写文件时出错。多半是杀毒软件拦住了：请把安装程序和安装位置加入信任后点“重试”，或者改用免安装版 {#PortableName}。出错的文件：
ErrorRenamingTemp=往安装位置写文件时出错。多半是杀毒软件拦住了：请把安装程序和安装位置加入信任后点“重试”，或者改用免安装版 {#PortableName}。出错的文件：
ErrorReplacingExistingFile=替换下面这个文件时出错。如果 NS 工具箱还开着，请先关掉它；也可能是杀毒软件拦住了：
ErrorExecutingProgram=打不开这个程序：%n%1%n%n多半是杀毒软件把它删了或者拦住了。请把安装文件夹加入杀毒软件的信任后重新安装，或者改用免安装版 {#PortableName}。

[Tasks]
Name: "desktopicon"; Description: "在桌面创建快捷方式"
Name: "startmenuicon"; Description: "在开始菜单创建快捷方式"

[InstallDelete]
; 先清掉旧版的程序文件，免得新版里已经删掉的文件（比如去掉的工具）还留着
Type: filesandordirs; Name: "{app}\_internal"
; 这次没勾的快捷方式，删掉以前建的
Type: files; Name: "{autodesktop}\{#AppName}.lnk"; Tasks: not desktopicon
Type: files; Name: "{autoprograms}\{#AppName}.lnk"; Tasks: not startmenuicon

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[UninstallDelete]
; 工具是运行时才加载的，Python 会在 _internal\tools 里留下 __pycache__，这些不是安装程序装的
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#ExeName}"; WorkingDir: "{app}"; Tasks: desktopicon
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#ExeName}"; WorkingDir: "{app}"; Tasks: startmenuicon

[Run]
Filename: "{app}\{#ExeName}"; WorkingDir: "{app}"; Description: "打开 {#AppName}"; Flags: nowait postinstall skipifsilent; Check: InstallDone
Filename: "{app}\{#ExeName}"; WorkingDir: "{app}"; Flags: nowait; Check: UpdateDone

[Code]
const
  NL = #13#10;
  BM_CLICK = $00F5;
  DataFolder = '{localappdata}\NXToolbox';
  WaitQuietly = 15;        { 刚点了更新或者刚关掉工具箱时，先不出声等一会儿（每次 0.2 秒） }
  WaitUpdate = 100;        { 在线更新最多等 20 秒，工具箱会自己退出 }

var
  UpdateMode: Boolean;
  OldUpdateDir: String;       { 旧版工具箱的在线更新（--install-to）要装到的位置 }
  OldUpdateTasks: String;
  Checked: Boolean;
  Complete: Boolean;
  RemoveData: Boolean;

function IsUpdate: Boolean;
begin
  Result := UpdateMode;
end;

function HasParam(const Name: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
    if CompareText(ParamStr(I), Name) = 0 then begin
      Result := True;
      Exit;
    end;
end;

function ParamAfter(const Name: String): String;
var
  I: Integer;
begin
  Result := '';
  for I := 1 to ParamCount - 1 do
    if CompareText(ParamStr(I), Name) = 0 then begin
      Result := ParamStr(I + 1);
      Exit;
    end;
end;

function SamePath(const A, B: String): Boolean;
begin
  Result := CompareText(RemoveBackslashUnlessRoot(A), RemoveBackslashUnlessRoot(B)) = 0;
end;

{ 等工具箱的窗口全部关掉。每个工具箱进程都持有这个互斥量。 }
function WaitUntilClosed(Tries: Integer): Boolean;
begin
  while CheckForMutexes('{#RunningMutex}') and (Tries > 0) do begin
    Sleep(200);
    Tries := Tries - 1;
  end;
  Result := not CheckForMutexes('{#RunningMutex}');
end;

{ 不显示界面（/SILENT、/VERYSILENT）时不问：问了也没人答，接着装，关闭程序的检查会处理还开着的工具箱 }
function AskToClose(const What: String; Silent: Boolean): Boolean;
begin
  Result := True;
  if WaitUntilClosed(WaitQuietly) or Silent then
    Exit;
  repeat
    if MsgBox('NS 工具箱还开着。请先关掉它的所有窗口，再点“确定”继续' + What + '。', mbError, MB_OKCANCEL) = IDCANCEL then begin
      Result := False;
      Exit;
    end;
  until WaitUntilClosed(5);
end;

{ 旧版安装程序登记的位置，那里的程序还在才算数 }
function OldInstallDir(var Dir: String): Boolean;
begin
  Result := RegQueryStringValue(HKCU, '{#OldUninstallKey}', 'InstallLocation', Dir)
            and FileExists(AddBackslash(Dir) + '{#ExeName}');
end;

function DefaultDir(Param: String): String;
var
  Dir: String;
begin
  if OldInstallDir(Dir) then
    Result := RemoveBackslashUnlessRoot(Dir)
  else
    Result := ExpandConstant('{userpf}\NXToolbox');
end;

{ 旧版安装程序记下的快捷方式设置：关掉的这次也不建 }
function OldUpdaterTasks: String;
var
  Flag: Cardinal;
begin
  Result := '';
  if RegQueryDWordValue(HKCU, '{#OldUninstallKey}', 'DesktopShortcut', Flag) and (Flag = 0) then
    Result := '!desktopicon';
  if RegQueryDWordValue(HKCU, '{#OldUninstallKey}', 'StartMenuShortcut', Flag) and (Flag = 0) then begin
    if Result <> '' then
      Result := Result + ',';
    Result := Result + '!startmenuicon';
  end;
end;

{ 已经装好了同一个版本（比如 1.0 更新后留下的这个安装程序又被双击了）：可以直接打开、重新安装或者卸载。
  返回 True 表示用户选了打开、卸载或者关掉了对话框，这次不安装 }
function OpenedInstalled: Boolean;
var
  Version, Dir, Uninstaller: String;
  Code: Integer;
begin
  Result := False;
  if not RegQueryStringValue(HKCU, '{#InnoUninstallKey}', 'DisplayVersion', Version) or (Version <> '{#AppVersion}') then
    Exit;
  if not RegQueryStringValue(HKCU, '{#InnoUninstallKey}', 'InstallLocation', Dir) or not FileExists(AddBackslash(Dir) + '{#ExeName}') then
    Exit;
  { 三个按钮的顺序只能是 重试、忽略、中止 }
  case TaskDialogMsgBox('{#AppName} {#AppVersion} 已经装好了', '以后用桌面或开始菜单里的快捷方式打开就行。' + NL +
                        '要卸载的话，也可以在系统设置的“已安装的应用”里卸载。',
                        mbInformation, MB_ABORTRETRYIGNORE, ['打开 {#AppName}', '重新安装', '卸载'], 0) of
    IDRETRY:
      Exec(AddBackslash(Dir) + '{#ExeName}', '', Dir, SW_SHOW, ewNoWait, Code);
    IDIGNORE:
      Exit;
    IDABORT:
      if RegQueryStringValue(HKCU, '{#InnoUninstallKey}', 'UninstallString', Uninstaller) then
        Exec(RemoveQuotes(Uninstaller), '', Dir, SW_SHOW, ewNoWait, Code);
  end;
  Result := True;
end;

function InitializeSetup: Boolean;
var
  Dir: String;
begin
  Result := False;
  Dir := ParamAfter('--install-to');
  if Dir <> '' then begin
    OldUpdateDir := RemoveBackslashUnlessRoot(Dir);
    OldUpdateTasks := OldUpdaterTasks;
    Log('旧版工具箱的在线更新，装到：' + OldUpdateDir);
  end;
  UpdateMode := (OldUpdateDir <> '') or HasParam('/NXUPDATE');
  if UpdateMode then begin
    { 关不掉也接着装：关闭程序的检查（CloseApplications）会处理还开着的旧版 }
    WaitUntilClosed(WaitUpdate);
  end else begin
    if not WizardSilent and OpenedInstalled then
      Exit;
    if not AskToClose('安装', WizardSilent) then
      Exit;
  end;
  Result := True;
end;

procedure InitializeWizard;
begin
  if OldUpdateDir <> '' then
    WizardForm.DirEdit.Text := OldUpdateDir;
end;

{ 旧版工具箱的在线更新：不问任何问题，只显示安装进度，装完自己关掉 }
function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := OldUpdateDir <> '';
  if Result and (PageID = wpSelectTasks) and (OldUpdateTasks <> '') then
    WizardSelectTasks(OldUpdateTasks);
end;

{ 所有页面都跳过时，准备安装页（第一个页面）还是会出来；替用户点“安装”。完成页同理。
  页面这时还没显示出来，直接点不管用，要发一个点击消息排在后面 }
procedure CurPageChanged(CurPageID: Integer);
begin
  if (OldUpdateDir <> '') and ((CurPageID = wpReady) or (CurPageID = wpFinished)) then
    PostMessage(WizardForm.NextButton.Handle, BM_CLICK, 0, 0);
end;

function FolderHasOtherThings(const Dir: String): Boolean;
var
  Found: TFindRec;
begin
  Result := False;
  if not DirExists(Dir) or FileExists(AddBackslash(Dir) + '{#ExeName}') then
    Exit;
  if FindFirst(AddBackslash(Dir) + '*', Found) then
    try
      repeat
        if (Found.Name <> '.') and (Found.Name <> '..') then begin
          Result := True;
          Exit;
        end;
      until not FindNext(Found);
    finally
      FindClose(Found);
    end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpSelectDir) and FolderHasOtherThings(WizardDirValue) then begin
    MsgBox('这个文件夹里已经有别的东西了，请换一个位置。' + NL + NL +
           '点“浏览”选好位置后，会自动装进里面的 NXToolbox 文件夹。', mbError, MB_OK);
    Result := False;
  end;
end;

{ 逐个核对装上的文件。返回不见了的个数，Sample 是前几个的名字 }
function CountMissing(var Sample: String): Integer;
var
  App: String;
  Lines: TArrayOfString;
  I: Integer;
begin
  App := AddBackslash(ExpandConstant('{app}'));
  Sample := '';
  if not LoadStringsFromFile(App + '_internal\files.txt', Lines) then begin
    Sample := '_internal\files.txt';
    Result := 1;
    Exit;
  end;
  Result := 0;
  for I := 0 to GetArrayLength(Lines) - 1 do
    if (Lines[I] <> '') and not FileExists(App + Lines[I]) then begin
      Log('装上后不见了：' + Lines[I]);
      Result := Result + 1;
      if Result <= 3 then
        Sample := Sample + NL + '  ' + Lines[I];
    end;
end;

procedure CheckFiles;
var
  Missing: Integer;
  Sample: String;
begin
  Checked := True;
  Missing := CountMissing(Sample);
  Complete := Missing = 0;
  if Complete then
    Exit;
  { 在线更新不带 /SUPPRESSMSGBOXES，用户能看到；别人用 /SUPPRESSMSGBOXES 静默安装时只记进日志 }
  SuppressibleMsgBox(Format('有 %d 个文件刚装上就不见了，比如：', [Missing]) + NL + Sample + NL + NL +
         '多半是杀毒软件（360、火绒、电脑管家、Windows 安全中心等）把它们当成可疑文件删掉了。' +
         'NS 工具箱暂时没有数字签名，容易被误报。' + NL + NL +
         '可以这样解决：' + NL +
         '1. 在杀毒软件的隔离区（或“恢复区”）里恢复这些文件，把安装文件夹加入信任，然后重新安装。' + NL +
         '2. 或者改用免安装版 {#PortableName}：解压后双击里面的 {#ExeName}。解压出来的文件夹也要加入信任。' + NL + NL +
         '安装位置：' + ExpandConstant('{app}'), mbError, MB_OK, IDOK);
end;

{ 装好的文件都还在。[Run] 里不带 postinstall 的一项在 ssPostInstall 之前就执行，所以第一次用到时才核对 }
function FilesComplete: Boolean;
begin
  if not Checked then
    CheckFiles;
  Result := Complete;
end;

{ 自己装的：完成页上给一个“打开”的勾 }
function InstallDone: Boolean;
begin
  Result := not UpdateMode and FilesComplete;
end;

{ 在线更新装好了：自动打开工具箱 }
function UpdateDone: Boolean;
begin
  Result := UpdateMode and FilesComplete;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Dir: String;
begin
  if CurStep <> ssPostInstall then
    Exit;
  { 旧版安装程序的登记：装在同一个位置的话已经被这次安装接替了 }
  if RegQueryStringValue(HKCU, '{#OldUninstallKey}', 'InstallLocation', Dir) and SamePath(Dir, ExpandConstant('{app}')) then
    RegDeleteKeyIncludingSubkeys(HKCU, '{#OldUninstallKey}');
  if not FilesComplete then
    Log('有文件不见了，已经告诉用户');
end;

function InitializeUninstall: Boolean;
begin
  Result := AskToClose('卸载', UninstallSilent);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usUninstall) and not UninstallSilent then
    RemoveData := MsgBox('要同时删除你的数据吗？' + NL + NL +
                         '包括设置、快照、日志和下载的固件，在 ' + ExpandConstant(DataFolder) + '。' + NL +
                         '选“否”的话它们会留着，重新安装后还能用。', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  if (CurUninstallStep = usPostUninstall) and RemoveData then
    DelTree(ExpandConstant(DataFolder), True, True, True);
end;
