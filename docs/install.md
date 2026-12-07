# 安裝

第一次在一台電腦上準備執行環境的步驟。平常的開啟與關閉見 [播放器](player.md)。目前只支援 Windows。

## 需要的東西

- **Irodori-TTS**：放在專案最上層的 `Irodori-TTS/`。伺服器、測試與工具都用它的 Python 環境（`Irodori-TTS/.venv/Scripts/python.exe`，Python 3.10），不另外建立環境；沒有語音、不打算合成時也需要這個環境才能啟動伺服器。
- **ffmpeg**：要在 PATH 裡。語音存成 Opus，沒有語音時的無聲檔也由它產生。
- **Node.js**：建置播放器頁面用。第一次啟動時 `tools/start_app.ps1` 會自己執行 `npm install` 與 `npm run build`。
- **Microsoft Edge**：播放器以 Edge 的應用程式視窗開啟；沒有 Edge 時用預設瀏覽器。
- **文字生成的接口**：至少一種，見 [AI 接口](ai-interfaces.md)。
- **NVIDIA 顯示卡**：只有要合成語音或用語音輸入時才需要。

## 步驟

1. 取得 [Irodori-TTS](https://github.com/Aratako/Irodori-TTS)，放到專案最上層並命名為 `Irodori-TTS`。
2. 在 `Irodori-TTS/` 裡照它自己的說明建立 `.venv`（`uv sync`，有 NVIDIA 顯示卡時加上對應的 CUDA extra）。伺服器用到的 FastAPI、uvicorn、soundfile 等套件都在這個環境裡。
3. 要合成語音：下載模型 `Aratako/Irodori-TTS-v4.1-Small` 到 `Irodori-TTS/.cache/huggingface`。播放器啟動時是離線模式（`HF_HUB_OFFLINE=1`），不會自己下載。要用語音輸入時另外下載 `openai/whisper-large-v3-turbo`（見 [播放器](player.md) 的「語音輸入」）。
4. 要讓人物開口說話：把參考音訊放進各人物的 `voice_reference/`，做法見 [人物檔案](characters.md) 的「語音」。不放也能用，那位人物只顯示字幕。
5. 設定至少一種文字生成的接口（[AI 接口](ai-interfaces.md)）。
6. 雙擊 `Start-AI.cmd`。啟動失敗時看 `app/server/server-error.log`。

## 驗證狀態

這份步驟是照目前這台電腦的環境整理的，還沒有在另一台電腦上從頭走過一次；Irodori-TTS 的安裝細節以它自己的說明為準。
