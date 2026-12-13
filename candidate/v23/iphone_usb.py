"""Experimental Windows USB import through the Explorer portable-device namespace.
Read-only on device. Shell CopyHere is asynchronous: exact reported size and exclusive
local read checks are required. SHA256 verifies the subsequent local publication,
not the original device bytes. Unsupported/ambiguous transfers fail closed.
"""
from __future__ import annotations
import base64, json, os, shutil, subprocess, threading, time
from dataclasses import dataclass
from pathlib import Path
from takeout import MEDIA, safe_relative, reject_links
from safe_file_engine import compute_sha256, SafetyError

# ASCII only: Windows PowerShell 5.1 -EncodedCommand uses UTF-16LE.
_PS = r'''
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$q = ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
$shell = New-Object -ComObject Shell.Application
$pc = $shell.NameSpace(17)
if ($null -eq $pc) { throw 'This PC namespace unavailable' }
function Devices {
    foreach ($i in $pc.Items()) {
        if ($i.IsFolder -and -not $i.IsFileSystem -and [string]$i.Path) { $i }
    }
}
function Emit($value) { ConvertTo-Json -InputObject $value -Depth 8 -Compress }
if ($q.op -eq 'devices') {
    $rows = @(); foreach ($i in (Devices)) { $rows += [pscustomobject]@{id=[string]$i.Path;name=[string]$i.Name} }
    Emit @($rows); exit 0
}
$device = @(Devices | Where-Object { [string]$_.Path -ceq [string]$q.device })
if ($device.Count -ne 1) { throw 'Portable device disconnected or ambiguous; unlock and trust iPhone' }
$extensions = @('.jpg','.jpeg','.heic','.heif','.png','.gif','.webp','.tif','.tiff','.bmp','.dng','.raw','.mov','.mp4','.m4v','.avi','.mkv','.3gp')
$rows = New-Object 'System.Collections.Generic.List[object]'
$seen = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
$wanted = @{}; foreach ($r in $q.items) { if ($null -ne $r) { $wanted[[string]$r.id] = $r } }
$matched = @{}
$visits = 0
function Walk($folder, [string[]]$parts, [int]$depth) {
    if ($null -eq $folder -or $depth -gt 32) { throw 'Cannot read portable folder or depth limit' }
    foreach ($item in $folder.Items()) {
        $script:visits++; if ($script:visits -gt 250000) { throw 'Device item limit exceeded' }
        $id = [string]$item.Path
        if (-not $id -or -not $seen.Add($id)) { throw 'Empty or duplicate portable item ID' }
        if ($item.IsFolder) { Walk ($item.GetFolder) ($parts + @([string]$item.Name)) ($depth+1); continue }
        $name = ''; try { $name = [string]$item.ExtendedProperty('System.FileName') } catch {}
        if (-not $name) { $name = [string]$item.Name }
        if ($extensions -notcontains [IO.Path]::GetExtension($name).ToLowerInvariant()) { continue }
        $size = 0L
        try { $size = [int64]$item.ExtendedProperty('System.Size') } catch {}
        if ($size -le 0) { try { $size = [int64]$item.Size } catch {} }
        $group = $parts -join '/'
        if ($q.op -eq 'scan') {
            $rows.Add([pscustomobject]@{id=$id;name=$name;group=$group;size=$size})
        } elseif ($wanted.ContainsKey($id)) {
            $r = $wanted[$id]
            if ($name -cne [string]$r.name -or $group -cne [string]$r.group -or $size -ne [int64]$r.size -or $size -le 0) { throw 'Device item changed since scan' }
            $matched[$id] = $item
        }
    }
}
Walk ($device[0].GetFolder) @() 0
if ($q.op -eq 'scan') { Emit @($rows.ToArray()); exit 0 }
if ($q.op -ne 'copy') { throw 'Unknown operation' }
if ($matched.Count -ne $wanted.Count) { throw 'Selected items missing; reconnect and scan again' }
$completed = 0
foreach ($r in $q.items) {
    $dir = [string]$r.target
    if (-not [IO.Directory]::Exists($dir) -or [IO.Directory]::GetFileSystemEntries($dir).Length -ne 0) { throw 'Staging directory must be empty' }
    $dest = $shell.NameSpace($dir)
    if ($null -eq $dest) { throw 'Staging folder unavailable' }
    $dest.CopyHere($matched[[string]$r.id], 4+16+1024)
    $watch = [Diagnostics.Stopwatch]::StartNew()
    $stable = 0
    $lastLength = -1L
    $progress = [Diagnostics.Stopwatch]::StartNew()
    $file = Join-Path $dir ([string]$r.name)
    $limit = [Math]::Max(120, [Math]::Min(3600, 60 + [Math]::Ceiling([double]$r.size / 262144)))
    while ($watch.Elapsed.TotalSeconds -lt $limit) {
        Start-Sleep -Milliseconds 400
        if ($progress.Elapsed.TotalSeconds -ge 45) { throw 'USB transfer stalled or disconnected; reconnect and rescan' }
        if ([IO.File]::Exists($file)) {
            try { $length = ([IO.FileInfo]::new($file)).Length; if ($length -gt $lastLength) { $lastLength = $length; $progress.Restart() } } catch {}
            try {
                $s = [IO.File]::Open($file, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::None)
                try { if ($s.Length -eq [int64]$r.size) { $stable++ } else { $stable = 0 } } finally { $s.Dispose() }
            } catch { $stable = 0 }
            if ($stable -ge 3) { break }
        } else { $stable = 0 }
    }
    if ($stable -lt 3 -or [IO.Directory]::GetFileSystemEntries($dir).Length -ne 1) { throw ('Copy incomplete, changed size, or filename mismatch: '+[string]$r.name) }
    $rows.Add([pscustomobject]@{id=[string]$r.id;size=[int64]$r.size})
    $completed++
    if ($q.progress_path) { [IO.File]::WriteAllText([string]$q.progress_path, [string]$completed) }
}
Emit @($rows.ToArray())
'''

@dataclass(frozen=True)
class Device:
    id: str
    name: str

@dataclass(frozen=True)
class MediaItem:
    id: str
    name: str
    group: str
    size: int

def communicate_cancellable(process, payload, cancel, timeout, on_poll=None):
    """Poll in worker, reap only our child; never terminate Explorer or other jobs."""
    deadline=time.monotonic()+timeout
    first=True
    try:
        while True:
            if cancel.is_set():raise SafetyError('USB 操作已取消；請重新連線後掃描')
            remaining=deadline-time.monotonic()
            if remaining<=0:raise SafetyError('USB 操作逾時；請重新連線後掃描')
            try:
                out,err=process.communicate(input=payload if first else None,timeout=min(.25,remaining))
            except subprocess.TimeoutExpired:
                first=False
                if on_poll is not None:on_poll()
                continue
            if cancel.is_set():raise SafetyError('USB 操作已取消；請重新連線後掃描')
            return out,err
    except BaseException:
        if process.poll() is None:process.kill()
        try:process.communicate(timeout=3)
        except subprocess.TimeoutExpired:pass
        raise

class ShellBridge:
    def __init__(self,cancel=None,progress=None):self.cancel=cancel or threading.Event();self.progress=progress
    def __call__(self, request, timeout=60):
        if os.name != 'nt': raise SafetyError('iPhone USB 匯入僅支援 Windows')
        if self.cancel.is_set():raise SafetyError('USB 操作已取消')
        ps=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
        if not ps.is_file(): raise SafetyError('Windows PowerShell 不可用')
        command=base64.b64encode(_PS.encode('utf-16-le')).decode('ascii')
        p=subprocess.Popen([str(ps),'-NoProfile','-NonInteractive','-STA','-EncodedCommand',command],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        marker=request.get('progress_path');items=request.get('items',[]);last=0
        def poll_progress():
            nonlocal last
            if not marker or not self.progress:return
            try:n=int(Path(marker).read_text(encoding='ascii'))
            except (OSError,ValueError):return
            if last<n<=len(items):
                last=n;self.progress('USB 複製',n,len(items),items[n-1]['name'])
        out,err=communicate_cancellable(p,json.dumps(request,ensure_ascii=True).encode('utf-8'),self.cancel,timeout,poll_progress)
        poll_progress()
        if p.returncode: raise SafetyError('Windows USB 讀取失敗：'+err.decode('utf-8','replace')[-1800:])
        try: result=json.loads(out.decode('utf-8-sig'))
        except (ValueError,UnicodeError) as e: raise SafetyError('Windows USB 回傳格式錯誤') from e
        if not isinstance(result,list):raise SafetyError('Windows USB 回傳不是清單')
        return result

class IPhoneUSB:
    def __init__(self,bridge=None): self.bridge=bridge or ShellBridge()
    def devices(self):
        rows=self.bridge({'op':'devices'})
        devices=[Device(str(r['id']),str(r['name'])) for r in rows]
        if any(not d.id or not d.name for d in devices) or len({d.id for d in devices})!=len(devices):raise SafetyError('裝置識別資料異常')
        return devices
    def scan(self,device):
        # Large libraries may need longer than 90 seconds to enumerate.
        rows=self.bridge({'op':'scan','device':device.id},timeout=900)
        items=[];seen=set()
        for r in rows:
            name=str(r['name']);group=str(r['group']);id=str(r['id']);size=int(r['size'])
            if not id or id.casefold() in seen:raise SafetyError('裝置媒體 ID 重複或空白')
            seen.add(id.casefold())
            # Device names cannot create a path or collide with Windows reserved names.
            if '/' in name or '\\' in name or len(safe_relative(name).parts)!=1:raise SafetyError('裝置檔名不安全')
            if Path(name).suffix.lower() not in MEDIA:continue
            items.append(MediaItem(id,name,group,size))
        return sorted(items,key=lambda a:(a.group.casefold(),a.name.casefold(),a.id))
    def stage(self,device,items,workspace,dest,progress=None,*,native_publish=False):
        items=list(items);root=reject_links(workspace);dest=reject_links(dest)
        cancel=getattr(self.bridge,'cancel',None)
        def check_cancel():
            if cancel is not None and cancel.is_set():raise SafetyError('USB 操作已取消，暫存隔離保留')
        check_cancel()
        if not root.is_dir() or any(root.iterdir()):raise SafetyError('暫存資料夾必須為空')
        if root==dest or root in dest.parents or dest in root.parents:raise SafetyError('暫存與目的路徑重疊')
        if not dest.is_dir():raise SafetyError('目的資料夾不存在')
        if not items:raise SafetyError('沒有選取可匯入的媒體')
        if any(not i.id for i in items) or len({i.id.casefold() for i in items})!=len(items):raise SafetyError('選取項目重複')
        if any(i.size<=0 for i in items):raise SafetyError('裝置未提供可靠檔案大小，為安全起見停止；請使用保留原始檔設定')
        def root_identity(folder):
            p=reject_links(folder);st=p.stat()
            if not p.is_dir():raise SafetyError('USB 暫存或目的資料夾已失聯')
            return st.st_dev,st.st_ino
        root_id=root_identity(root);dest_id=root_identity(dest)
        def check_roots():
            check_cancel()
            if root_identity(root)!=root_id or root_identity(dest)!=dest_id:
                raise SafetyError('USB 暫存或目的磁碟身分變更；停止匯入')
        # Validate the entire manifest before creating any staging directories.
        for i in items:
            check_cancel()
            if '/' in i.name or chr(92) in i.name or len(safe_relative(i.name).parts)!=1:
                raise SafetyError('裝置檔名不安全')
        total=sum(i.size for i in items)
        # If same volume, space for both copies. st_dev is also used on Windows.
        same=root.stat().st_dev==dest.stat().st_dev
        reserve=16*1024*1024
        if native_publish and not same:raise SafetyError("暫存與目的必須同磁碟")
        if shutil.disk_usage(root).free < total*(2 if same and not native_publish else 1)+reserve or shutil.disk_usage(dest).free < total+reserve:raise SafetyError('暫存或目的磁碟容量不足')
        requests=[];expected={}
        for index,i in enumerate(items):
            check_roots()
            if '/' in i.name or '\\' in i.name or len(safe_relative(i.name).parts)!=1:raise SafetyError('裝置檔名不安全')
            folder=root/f'{index:07d}';folder.mkdir();target=folder/i.name
            requests.append(dict(id=i.id,name=i.name,group=i.group,size=i.size,target=str(folder)))
            expected[i.id]=(i,target)
        check_roots()
        marker=root/'.usb-progress'
        if progress:progress('USB 複製',0,len(items),'')
        result=self.bridge({'op':'copy','device':device.id,'items':requests,'progress_path':str(marker)},timeout=300+sum(max(120,min(3600,60+(i.size+262143)//262144)) for i in items))
        check_roots()
        actual={str(r['id']):int(r['size']) for r in result}
        if len(result)!=len(items) or actual!={i.id:i.size for i in items}:raise SafetyError('USB 匯入未完整完成')
        paths=[];groups={};hashes={}
        if progress:progress('暫存驗證',0,len(items),'')
        from organize import file_identity,check_identity
        for n,(i,target) in enumerate(expected.values(),1):
            check_roots()
            reject_links(target)
            if not target.is_file() or target.stat().st_size!=i.size or list(target.parent.iterdir())!=[target]:raise SafetyError('USB 暫存檔案大小或名稱不符')
            identity=file_identity(target)
            hashes[target]=compute_sha256(target,cancel=cancel)
            check_identity(target,identity);check_roots()
            paths.append(target);groups[target]=i.group
            if progress:progress('暫存驗證',n,len(items),i.name)
        check_roots()
        marker.unlink(missing_ok=True)
        return paths,groups,hashes


def paired_selection(all_items, selected):
    """Expand selected recognized HEIC/MOV pairs within the same device folder."""
    selected_ids={i.id for i in selected};groups={}
    for i in all_items:groups.setdefault((i.group,Path(i.name).stem.casefold()),[]).append(i)
    for g in groups.values():
        if len(g)==2 and {Path(i.name).suffix.lower() for i in g} in ({'.heic','.mov'},{'.heif','.mov'}) and any(i.id in selected_ids for i in g):selected_ids.update(i.id for i in g)
    return [i for i in all_items if i.id in selected_ids]


def publish_staged_media(manager, paths, groups, hashes, workspace, *, rename=False, cancel=None, progress=None):
    """Publish verified USB staging on destination volume via no-clobber rename.

    Only owned staging files can be moved. Phone contents are never changed.
    Cancellation occurs between media groups. On failure retain unpublished staging;
    a failed group is rolled back when safely possible. No second full data copy.
    """
    from import_export import find_existing_imports, verify_existing_imports, import_groups
    from organize import file_identity, check_identity, native_move
    root=reject_links(manager.library_dir);stage=reject_links(workspace)
    if not root.is_dir() or not stage.is_dir() or stage==root or stage in root.parents or root in stage.parents or stage.stat().st_dev!=root.stat().st_dev:
        raise SafetyError('USB 暫存隔離或目的磁碟無效')
    stage_id=(stage.stat().st_dev,stage.stat().st_ino);root_id=(root.stat().st_dev,root.stat().st_ino)
    def check_roots():
        for folder,identity in ((stage,stage_id),(root,root_id)):
            reject_links(folder);st=folder.stat()
            if not folder.is_dir() or (st.st_dev,st.st_ino)!=identity:raise SafetyError('USB 暫存或目的資料夾已變更')
    def check_cancel():
        if cancel is not None and cancel.is_set():raise SafetyError('匯入已取消；已完成檔案保留，未完成暫存隔離')
    paths=list(paths)
    if len(paths)!=len(hashes) or set(paths)!=set(hashes) or any(not reject_links(x).is_relative_to(stage) for x in paths):raise SafetyError('USB 暫存清單不符')
    plan=manager.preview_import(paths,source_groups=groups,cancel=cancel,progress=progress,staged_hashes=hashes,read_dates=rename,native_publish=True)
    matched=find_existing_imports(plan,root,cancel=cancel,progress=progress)
    verify_existing_imports(plan,matched,root,cancel)
    identities={}
    # Verify staged content again before writing anything; no copy or image decoding.
    for n,a in enumerate(plan,1):
        check_cancel();check_roots();identity=file_identity(a.source)
        if identity[2]!=a.size or compute_sha256(a.source,cancel=cancel)!=a.sha256:raise SafetyError('USB 暫存內容已變更')
        check_identity(a.source,identity);identities[a.source]=identity
        if progress:progress('驗證暫存',n,len(plan),a.source.name)
    done=[];published=0
    for group in import_groups(plan):
        check_cancel();check_roots()
        if all(a.source in matched for a in group):continue
        if any(a.source in matched for a in group):raise SafetyError('USB 配對比對結果不完整')
        moved=[]
        try:
            for a in group:
                check_roots();check_identity(a.source,identities[a.source])
                if not reject_links(a.dest).is_relative_to(root):raise SafetyError('USB 目的路徑不符')
                native_move(a.source,a.dest,identities[a.source]);moved.append(a)
        except Exception as exc:
            for a in reversed(moved):
                try: native_move(a.dest,a.source,identities[a.source])
                except Exception as rollback:raise SafetyError(f'USB 配對復原失敗，保留暫存及已發布檔案：{rollback}') from exc
            raise
        done.extend(group);published+=len(group)
        if progress:progress('安全匯入',published,len(plan)-len(matched),group[-1].dest.name)
    return done,matched
