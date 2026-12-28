# AI 接口

人物、聲音與模型接口各自獨立。所有接口都不要求安裝桌面版；CLI 需安裝命令列工具並登入，API 則直接由播放器伺服器呼叫。

## 播放器設定

1. 開啟「設定 → AI 接口」子選單，選擇預設接口。
   設定首頁的接口摘要顯示目前人物生效的接口；開啟各人物指定後，摘要會反映該人物的選擇。
2. 點接口列表中的項目進入該接口頁面。列表右側顯示是否已安裝或已設定金鑰。CLI 可留空執行檔欄位讓程式自動尋找；找不到時填入原生執行檔的完整路徑。Windows 使用 `.exe`；Codex 的 npm 啟動腳本可作為安裝位置提示，播放器會解析至套件中的原生執行檔（新版套件放在 `vendor/<平台>/bin/`，舊版在 `vendor/<平台>/codex/`），不透過 shell 傳送對話；套件裡找不到原生執行檔時直接提示缺少，不改用其他安裝。PATH 上沒有 `codex` 時，才搜尋獨立安裝與 Codex 桌面版自帶的版本目錄。
3. 模型可從清單選擇或手動輸入 ID；API 必須填模型。「進階」顯示點故事與閒聊／跑團的模型及推理強度，可分別設定，也能查看最近呼叫的模型。金鑰環境變數、免金鑰與 CLI 執行檔路徑同樣收在進階內。
4. 按底部的「儲存」；「還原」放棄未儲存的變更。尚未安裝或未設定完成的接口可以先保存，發送訊息時會提示缺少的項目。

「各人物使用不同接口」預設關閉：所有人物、點故事、閒聊均使用預設接口。開啟後展開五位人物的接口選單，未指定者沿用預設。再次關閉時，各指定仍保留，但不生效。聊天框不顯示也不切換接口；從設定頁儲存時會清除舊版留下的各模式覆寫。

設定存於 `app/ai-providers.json`，由所有人物共用，儲存後不需重啟。執行中的回覆會固定使用開始時的接口，接口設定必須等待所有回覆完成或停止後才能儲存。不同頁面同時編輯時，過期版本會被拒絕，需重新讀取。

對話紀錄與書庫屬於各自人物。點故事使用目前人物、接口及設定的工作階段。切換接口、模型或故事規則時，播放器以本人物的近期對話建立新的語境。

## 模型與推理強度

Codex 從已安裝 CLI 的 [model/list](https://learn.chatgpt.com/docs/app-server) 取得模型與各模型支援的推理強度，清單快取五分鐘；「重新讀取模型資訊」可立即更新。模型留空時顯示清單回報的預設模型，強度留空時使用該模型回報的預設強度；實際送出時明確傳入這兩個值。讀取清單不會生成回覆或建立對話。無法讀取時顯示未知，仍可手動指定，不臆測實際模型。

Antigravity 從已安裝 CLI 的 `agy models` 讀取可用模型，透過 `agy --print /model` 確認預設模型；查詢不生成回覆，也不變更 CLI 的預設設定，清單快取五分鐘。播放器將同一模型的強度版本合併為模型選單，再以推理強度選單選擇清單中存在的版本。閒聊傳入完整模型 ID，點故事依 ACP 工作階段提供的選項設定模型與強度。沒有強度版本的模型停用強度調整。另選的閒聊／跑團模型只繼承其支援的一般強度，否則採用該模型回報的預設值。手動指定的固定版本與強度衝突時會提示調整。

一般推理強度適用點故事；閒聊／跑團可另外指定模型與強度，留空會沿用一般設定。Codex 透過 `model_reasoning_effort` 傳入強度，Claude Code 與 Grok Build 使用 `--effort`，Antigravity 的非互動文字模式也使用 `--effort`。相容 API 會傳入 `reasoning_effort`，只有支援該參數的服務與模型能使用，否則應選預設。

模型與強度變更於儲存後的下一則訊息生效。「最近呼叫」保存各人物／模式最近回覆時的呼叫設定；供應商回傳模型 ID 時優先顯示該 ID，未回傳時顯示明確要求的模型。未能得知工具預設值時會標示未回報，不將推理 token 用量推算成強度。Claude 清單向已安裝的 Claude Code 讀取（串流模式的 initialize 請求，不送出提示、不生成回覆）；伺服器啟動時在背景先讀一次，設定頁直接顯示手上的清單，清單超過五分鐘時在背景更新、下次開啟才換成新的，只有「重新讀取模型資訊」會等 Claude Code 回覆。新模型隨 Claude Code 更新出現在清單裡。清單只列完整模型 ID：`opus`、`sonnet` 這類別名會隨 CLI 版本變動，改列它當下對應的那個 ID；模型留空時顯示 Claude Code 回報的預設模型，實際送出時不帶模型參數。各模型的強度取它回報的支援強度中播放器接受的那幾級。讀取失敗或找不到執行檔時改列內建的幾個模型並顯示原因，仍可手動指定模型 ID。模型資訊端點不回傳金鑰或對話內容。

## Windows CLI 安裝與登入

以下是供使用者在 PowerShell 執行的官方安裝指令；播放器本身不會下載軟體或替使用者登入。

### Claude Code 與 Codex

- Claude Code 使用現有安裝，登入入口為專案的 `Login-Claude.cmd`。
- [Codex CLI](https://learn.chatgpt.com/docs/cli) 使用 `codex login` 登入；`codex login status` 可確認狀態。播放器使用唯讀沙箱並忽略使用者的 `config.toml`，但 Codex 仍會讀取全域的 `~/.codex/AGENTS.md`（即 Codex 桌面版「設定 → 個人化」編輯的那份），裡面的人設指示會一起送進播放器的呼叫。點故事可用 `codex exec resume` 續接，閒聊使用非持久工作階段。
- 閒聊、讀後討論等語音對話每次透過 Claude Code 以外的 CLI 回話，都會在該對話資料夾寫下 `last_reply.log`：開始時間、接口、模型、強度與是否開放搜尋，以及每個步驟（搜尋關鍵字、回覆、用量）抵達的秒數和結束狀態；CLI 以失敗結束時另記它最後印出的幾行錯誤訊息（`stderr`）。下一則回覆開始時覆寫。Antigravity 被 Google 的內容安全審查擋下時，播放器顯示的是審查擋下而不是登入提示。回覆很慢時，看它判斷是在搜尋、在生成，還是遲遲沒有輸出。

### Antigravity

依 [官方 CLI 安裝說明](https://antigravity.google/docs/getting-started?tab=cli)：

```powershell
irm https://antigravity.google/cli/install.ps1 | iex
agy --version
agy
```

首次啟動完成終端設定與 Google 帳號登入。播放器會搜尋 PATH、`~/.local/bin`、`%LOCALAPPDATA%\agy\bin` 與 Windows WinGet 的 `%LOCALAPPDATA%\Microsoft\WinGet\Links`。安裝後可在播放器重新讀取模型資訊，或在設定填完整執行檔路徑。

個人 Google 帳號可經官方 CLI 登入；不將 Google 登入憑證轉成第三方 API 金鑰。Google AI Plus 的可用額度、模型與是否能加購點數，以登入後工具及 [官方方案頁](https://antigravity.google/docs/plans) 顯示為準；播放器不依訂閱名稱假定額外權益。CLI 支援 [非互動模式](https://antigravity.google/docs/cli/headless/)，不需桌面版常駐。

非互動文字模式的一則輸入訊息約 191,500 位元組（UTF-8）以後的內容會被 CLI 丟掉，不回報錯誤；對話放在提示最後，所以被丟掉的正好是使用者剛說的話。閒聊、聊書、跑團等文字呼叫的提示超過 150,000 位元組時，播放器在段落之間切成數則依序送入同一次執行，前幾則只要她回「好」，取最後一則的回覆；結果數少於送出的則數視為失敗。點故事走 ACP 工作階段，是否有同樣的上限尚未驗證。

### Grok Build

由 [官方 Grok Build 安裝頁](https://docs.x.ai/build/overview) 選擇 Windows PowerShell 安裝方式。安裝後執行：

```powershell
grok login
grok models
```

Grok 使用 Grok Build CLI 接口，沿用 `grok login` 的登入狀態，不需在播放器填 API 金鑰。播放器會搜尋 PATH、`~/.local/bin` 及 `~/.grok/bin/grok.exe`，也支援 `$GROK_HOME/bin`。從 `grok models` 讀取帳號可用模型與預設模型，快取五分鐘；在播放器可選模型及推理強度，CLI 未回報的預設強度顯示為未知。點故事使用 [ACP](https://docs.x.ai/build/cli/headless-scripting#agent-client-protocol-acp)，閒聊透過 headless 模式使用臨時 UTF-8 提示詞檔案。

## API

API 連線使用 OpenAI 相容的 `POST /chat/completions`，支援 DeepSeek、Grok 及其他相容服務。網址可填基底網址（如 `https://服務/v1`），或完整 `/chat/completions` 路徑。

- [DeepSeek](https://api-docs.deepseek.com/)：基底網址 `https://api.deepseek.com`，預設模型 `deepseek-flash`，可改為帳號支援的其他模型。金鑰可填於設定，或由 `DEEPSEEK_API_KEY` 讀取。
- 已設定金鑰（或勾選不需要金鑰）的 API 接口，設定頁會向服務的 `GET /models` 讀取模型清單供選擇，快取五分鐘，「重新讀取模型資訊」可立即更新。服務有回報別名背後的版本時（DeepSeek 的 `deepseek-flash` 會回報如 `1214`），清單與「點故事／閒聊」那兩行會標出「（1214 版）」。這是讀取清單當下的版本；聊天回覆只回傳別名，「最近呼叫」不帶版本。服務沒有這個端點時清單留空，模型 ID 手動填寫。
- 「＋ 新增相容 API」可建立多組不同的網址、模型與金鑰。本機服務可用 HTTP，遠端服務需 HTTPS。不需驗證的本機服務可在「進階」勾選「不需要金鑰」。自行新增的接口可在其頁面刪除。

已存金鑰不回傳前端，留空會保留，勾選清除才會移除。更換網址不沿用本機已存金鑰，需重新填寫。金鑰保存在本機設定檔中，該檔已排除於 Git；也可只保存環境變數名稱。API 計費與 CLI／桌面產品訂閱分別以各服務規則為準。

## 故事與驗證範圍

Claude Code 使用自身的檔案工具。Codex、Antigravity 與 Grok Build 在可續接的 CLI 工作階段中呼叫播放器的本機故事 MCP。DeepSeek 與自訂相容 API 使用函式呼叫，點故事需選擇支援工具呼叫的模型。播放器在本機保存近期 API 故事訊息與完整的工具往返，供下次續接。

故事工具只接受目前人物書庫的相對路徑。工具負責讀寫書稿、查詢小說、檢查稿件、上架與排入預錄，角色的文字回覆可在工具執行前後顯示。Codex、Antigravity、Grok Build、DeepSeek 與自訂相容 API 共用修稿規則，已存檔的段落與術語表 `glossary.md` 用 `edit_file` 替換唯一且完全相符的片段，再用 `check_story` 驗稿。Grok Build 支援 ACP 的工具前置檢查時，播放器會攔下內建 `search_replace` 並提示改用故事工具，讓同一輪繼續。閒聊與跑團依各自槽位選擇接口。

`list_files` 把段落多的書的 `parts/` 合成一行（首尾檔名與段數），清單才不會長到 CLI 另存成檔案、也不會超過 1000 筆被截掉。書沒有讀後筆記時，讀 `discuss/notes.md` 回一句「還沒有讀後筆記」，不算錯誤。Antigravity 與 Grok Build 這一輪沒上架就停下時，播放器的提示只附最後一次仍未恢復的工具錯誤；她已經繞過去的錯誤不列。

Antigravity 已知會讓一輪提早結束的兩種情況：她改用內建的 shell 指令時播放器拒絕授權，CLI 會取消整輪；Google 端回 HTTP 400（她送出的工具呼叫格式壞掉）時 CLI 也直接結束，播放器收不到原因。所以 Antigravity 這一輪讀了原文卻沒上架就停下、她也沒有請使用者做選擇時，播放器自己再請她接著寫一次：先在同一段對話送一句接續提示（`story_tools.py` 的 `STORY_RETRY`），那一句送不進去（中斷的那一輪可能讓工作階段無法續接）就換新的工作階段把原本的請求重送一次，她從書的資料夾接上。重試後仍沒上架才顯示停下的提示，那時再說「繼續」。按停止不重試；Grok Build 不重試。離線測試涵蓋這三條路徑，尚未在播放器遇到真實的中斷來驗證，出過 HTTP 400 的工作階段能不能續接也未確認。逐步紀錄在 `~/.gemini/antigravity-cli/brain/<工作階段>/.system_generated/logs/transcript.jsonl`，工作階段編號見該人物 `stories/_chat/session.json`。

已驗證接口設定保存與切換、關閉開關時強制使用預設接口、人物與模式隔離、金鑰遮蔽及清除、模型與角色書傳遞、各 CLI 官方輸出格式解析、本機 HTTP API 實際傳輸、模擬接口故事寫入，以及網頁設定操作。

已用登入的 Codex、Grok Build 與 Antigravity 驗證本機故事工具讀檔和跨輪續接。已用本機相容 API 驗證函式呼叫、續接與上架。DeepSeek 真實帳號、長篇生成和語音播放仍待確認。

播放器等待模型 CLI 或 API 完成。API 建立連線時使用 120 秒的 socket 逾時。按停止會中止程序或中斷 API 連線，並丟棄停止後的回覆；供應商可能仍計算已處理的用量。

單人跑團、AI 自動跑團、三人跑團與 AI 三人跑團共用「跑團」接口槽（`trpg`）。載入既有設定時，舊 `relay` 槽讀成 `trpg`；兩個鍵都有時以 `trpg` 為準，載入不改寫設定檔。

三人桌沿用自動桌逐則呼叫說話者自己的 `trpg` 槽；劇本人數不明時的短判讀與自寫劇本使用主持人的閒聊槽，無工具。分集摘要使用主持人的 `trpg` 槽，不帶劇本、主持人筆記或客人筆記。
