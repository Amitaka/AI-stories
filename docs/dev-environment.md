# 開發環境的坑

在這台機器上改程式、跑測試時會踩到的問題與做法。播放器本身的啟動與故障排除在 [播放器](player.md)。

## `python` 指令是空殼

`python`、`python3` 在 PATH 上指向 `C:\Users\<使用者>\AppData\Local\Microsoft\WindowsApps\python`，是 Windows 商店的佔位程式：不執行任何東西、不印任何訊息，結束碼 49。用它跑腳本看起來像是安靜地成功了，其實什麼都沒做。

- 一律用專案自己的直譯器：`Irodori-TTS/.venv/Scripts/python.exe`（Python 3.10，伺服器與測試都用它）。
- 症狀：用腳本改檔案後沒有任何輸出，`git status` 也沒有變化；或接在後面的指令抱怨檔案不存在。
- 腳本最後印一行確認（例如 `print('ok')`），沒看到那一行就是沒有執行。
- 確認方式：`python --version` 沒有輸出、結束碼 49，就是空殼。

## 在 Git Bash 裡跑多行 Python

把含有引號與中文的多行 Python 直接用 heredoc 餵給直譯器，Bash 會在解析階段失敗（`unexpected EOF while looking for matching`），整段都不會執行。

- 把腳本寫成檔案（放工作階段的暫存資料夾），再用專案的直譯器執行那個檔案。
- 輸出含中文時先設 `PYTHONIOENCODING=utf-8`，否則終端機顯示成亂碼。

## 測試

- 伺服器：根目錄設 `PYTHONDONTWRITEBYTECODE=1`，執行 `Irodori-TTS/.venv/Scripts/python.exe -m unittest discover -s app/server/tests`；只跑一個檔案加 `-p "test_<名稱>.py"`。
- 伺服器整套測試目前全數通過，沒有已知的失敗：跑出失敗就是這次改出來的，或是測試的斷言沒跟上程式（提示的句子多了一欄這類），兩種都當場修掉，不留著每次回報。例外是清理暫存資料夾時偶發的錯誤（`WinError 32`、`WinError 145`，檔案被別的程序占用或資料夾還沒清空，出現在測試收尾刪 `Temp\tmp…` 的時候，每次落在不同的測試）：單獨重跑那一個測試會過，不算失敗。
- 要對照改動前的結果時不用 `git stash`：播放器伺服器在執行時會隨時改寫書庫的檔案（`batches.json` 等），還原會失敗。照下一條前端的做法，用 `git archive HEAD` 把上一版解到暫存資料夾再跑。
- 前端：在 `app/web` 執行 `node --test tests/*.test.mjs` 與 `npm run build`。
- 前端測試已知的失敗見 [驗證狀態](status.md)；要確認某個失敗是不是這次改出來的，把上一版的 `src` 與 `tests` 用 `git archive HEAD app/web/src app/web/tests` 解到 `app/web` 底下的暫存資料夾再跑一次（放在 `app/web` 底下才找得到 `node_modules`），跑完刪掉。
