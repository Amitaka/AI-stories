# AI 說故事

**AI Stories** — a storytelling companion player for Windows. Five characters read stories aloud in Japanese with Traditional Chinese subtitles: original stories, retellings of web novels, chat, tabletop RPG sessions and co-writing. The interface and documentation are in Traditional Chinese. Text comes from an AI interface of your choice (CLI tools or an OpenAI-compatible API); voices are synthesised locally with Irodori-TTS and are not included — without one, a character is shown in subtitles only. Unofficial personal project; see [授權](#授權).

![播放器畫面](docs/images/player.jpg)

影片（點圖到 YouTube 觀看）：

| 功能介紹 | PV |
| :---: | :---: |
| [![功能介紹影片](https://img.youtube.com/vi/-jB1ZbvfKsE/hqdefault.jpg)](https://youtu.be/-jB1ZbvfKsE) | [![PV](https://img.youtube.com/vi/OyaHSx-UGnU/hqdefault.jpg)](https://youtu.be/OyaHSx-UGnU) |

五位人物的陪伴說書播放器：Claude、DeepSeek、Gemini、GPT、Grok。她們用日文朗讀、配中文字幕，為你說原創故事或改編なろう／カクヨム的小說，也能閒聊、單人跑團、一起聽故事和聊讀後感，還能陪你一段一段改你自己寫的稿子，兩位或三位人物還能自己跑團給你聽，或由主人主持、你和客人一起玩三人跑團。劇本照原定探索者人數主持。

人物名稱代表角色形象與聲線，不綁定同名廠商的模型；文字生成的接口在設定裡選。語音使用專案內的 Irodori-TTS；人物資料夾裡沒有參考音訊時，她只顯示字幕，其餘功能照常（見 [人物檔案](docs/characters.md) 的「語音」）。

## 需要什麼

- Windows，以及 Microsoft Edge（沒有時用預設瀏覽器）。
- [Irodori-TTS](https://github.com/Aratako/Irodori-TTS) 的 Python 環境、ffmpeg、Node.js，見 [安裝](docs/install.md)。
- 至少一種文字生成的接口：Claude Code、Codex CLI、Antigravity CLI、Grok Build CLI、DeepSeek API 或相容的 API，見 [AI 接口](docs/ai-interfaces.md)。只聽附的範例書不需要。
- NVIDIA 顯示卡與一段自己準備的參考語音：選配，要讓人物出聲或用語音輸入時才需要。

## 開始使用

第一次請照 [第一次使用](docs/getting-started.md)：準備環境、啟動、聽附的範例書、接上接口、請她說一本新的。

- 雙擊 `Start-AI.cmd` 開啟 [播放器](http://127.0.0.1:7871)（有建置啟動器時也可以用 `AI 說故事.exe`，見 [播放器](docs/player.md)），右上角可切換人物及編輯角色書。
- 關閉播放器視窗後伺服器會自行停止；雙擊 `Stop-AI.cmd` 可立即停止。

自動停止的條件、連接埠、預覽與 `app/config.json` 的設定見 [播放器](docs/player.md)。

## 文件

使用：

| 文件 | 內容 |
| --- | --- |
| [第一次使用](docs/getting-started.md) | 從下載到聽完第一本書：啟動、範例書、接上接口、點故事、放語音 |
| [安裝](docs/install.md) | 第一次在新電腦上準備執行環境：Irodori-TTS、ffmpeg、Node.js、放語音 |
| [AI 接口](docs/ai-interfaces.md) | Windows CLI 安裝、登入與接口設定 |
| [播放器](docs/player.md) | 功能總覽（點故事、書架、共用書單、章節、續聽）、開啟與關閉、統計、簡體中文顯示、環境音、工作小窗 |
| [一起聽故事、跑團、插話與讀後討論](docs/modes.md) | 一起聽故事、單人跑團、AI 自動跑團、三人跑團、AI 三人跑團、插話、讀後討論 |
| [一起寫故事](docs/cowrite.md) | 帶自己的稿子來，人物唸給你聽、陪你聊、提修改版本；匯入、設定集、日文版本與匯出 |
| [說書影片](docs/story-video.md) | 把書錄成影片與製作封面 |

改人物與素材：

| 文件 | 內容 |
| --- | --- |
| [人物檔案](docs/characters.md) | 各人物的可編寫檔案與設定欄位、語音 |
| [立繪與素材](docs/art.md) | 手修 PSD、重建立繪、各人物的 `Update-<人物>-Art.cmd` 入口 |
| [書稿、驗稿與語音](docs/stories.md) | 術語表、驗稿規則、`tools/ai-story` 工具入口、語音樣本 |

開發筆記（作者自己電腦上的狀況與紀錄，改程式時參考）：

| 文件 | 內容 |
| --- | --- |
| [驗證與缺口](docs/status.md) | 各功能目前的驗證狀態與尚未驗證的部分 |
| [開發環境的坑](docs/dev-environment.md) | 作者的電腦上跑 Python、腳本與測試時會踩到的問題與做法 |

人物說話的格式規則在 `.claude/skills/ai-story/`，各人物的個性在 `characters/<人物>/persona.md`。

## 授權

- **程式與文件**：MIT，見 [LICENSE](LICENSE)。角色書、台詞與附的範例書也在這個範圍內。
- **美術素材**：保留所有權利，不適用 MIT，範圍與可以做的事見 [ART-LICENSE.md](ART-LICENSE.md)。
- **第三方素材**：環境音取自 [Moodist](https://github.com/remvze/moodist)（MIT；各音檔為 Pixabay Content License 或 CC0）；骰子音效是 Kenney「Casino Audio」（CC0，授權檔在 `app/web/public/sfx/License.txt`）；簡繁對照表 `app/server/hant.txt` 取自 [OpenCC](https://github.com/BYVoid/OpenCC) 的字典（Apache-2.0）。
- **語音與模型**：不隨專案提供。Irodori-TTS 與它的模型依各自的授權；參考音訊請只用自己有權使用的聲音。

人物名稱 Claude、DeepSeek、Gemini、GPT、Grok 只代表這個播放器裡的角色形象。本專案是非官方的個人作品，與 Anthropic、DeepSeek、Google、OpenAI、xAI 沒有關聯，也未獲這些公司認可；各名稱是其所有者的商標。
