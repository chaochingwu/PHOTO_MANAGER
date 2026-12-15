# PRISMORA V2.3 Beta 11 RC2 · CANDIDATE

Windows x64 相片管理工具。解壓縮 Windows ZIP 至可寫資料夾，保留整個 PRISMORA 目錄，執行 PRISMORA.exe。驗收期間請使用照片副本。使用者狀態仍儲存在 %LOCALAPPDATA%\PHOTO_MANAGER_V23，請勿直接以正式帳號的既有資料庫試跑。

## 在 Windows PowerShell 建置

使用 Python 3.12 x64（本機 3.12.10），於解壓後的原始碼根目錄執行。首次安裝相依套件需要 PyPI 連線。請使用乾淨的工作目錄，建置會替換 dist\PRISMORA。

```powershell
py -3.12 -m venv .venv
$env:Path = "$PWD\.venv\Scripts;$env:Path"
python -m pip install -r requirements-lock.txt
.\build.ps1
```

輸出為 dist\PRISMORA\PRISMORA.exe。字型、圖示、Qt 資源已隨附。字型授權見 candidate/v23/assets/Noto-OFL.txt。

## 開發及驗收規範

唯一開發分支為 develop/v2.3-r14-patch01。正式程式在 candidate/v23。candidate/qa 包含獨立媒體測試與效能比較基準。2026-12-15 清理：舊版根目錄 v22、v23、V2.0 ZIP、V22 驗收文件及過時建置流程已從此開發分支移除；完整歷史可由 Git commit 7e63d43107112bc03c77a128d6e6346fa1bd80e6 追溯與還原。保留 candidate/ 及現行 Windows QA。HOTFIX-10 仍待整合，非正式 Release。禁止覆寫原檔、以永久刪除代替回收，或在正式照片庫跑測試。保留相容的資料識別名稱。縮圖 SQLite 僅存可重建預覽，禁止套用其同步設定至相片資料庫。

在獨立 Windows 測試帳號及可互動桌面執行下列命令。原生測試需要建立符號連結的權限，會將產生的測試檔送往資源回收筒。各步驟須檢查結束碼。CI 完整流程見 .github/workflows/v23-windows-beta.yml。

```powershell
$env:PYTHONUTF8='1'
$env:GITHUB_WORKSPACE="$PWD"
$env:LOCALAPPDATA=(New-Item -Type Directory (Join-Path $env:TEMP ([guid]::NewGuid()))).FullName
$env:PM_QA_OUTPUT="$PWD\gui-qa\source"
Push-Location candidate/v23
python -m unittest discover -v
python -m unittest metadata_reader catalog_db -v
python main.py --smoke
Pop-Location
python candidate/qa/independent_release_qa.py
$env:PM_QA_OUTPUT="$PWD\gui-qa\packaged"
$env:LOCALAPPDATA=(New-Item -Type Directory (Join-Path $env:TEMP ([guid]::NewGuid()))).FullName
$process=Start-Process .\dist\PRISMORA\PRISMORA.exe -ArgumentList '--smoke' -Wait -PassThru
$process.ExitCode
```

每批修改先回歸，再提交。硬體驗收與自動化結果分開紀錄。正式 Release 和合併 main 須取得 Jason 核准。
