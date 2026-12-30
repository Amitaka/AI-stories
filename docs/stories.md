# 書稿、驗稿與語音

術語表、驗稿規則、故事工具入口與語音樣本。

## 術語表

- 點的書（原創與なろう／カクヨム改編）每本都有 `stories/<故事>/glossary.md`，分人物、地名、術語三節，每列記原文、日文稿（TTS 念法）、中文字幕、避免寫法與說明。格式見 [format.md](../.claude/skills/ai-story/format.md) 的「glossary.md」。
- 翻開新書時，人物在寫第一段之前先建術語表；每寫一段把新出現的名詞補進去，續寫時先讀術語表再寫，讓不同批次、不同工作階段的人名、地名與術語寫法一致。
- 續寫改編書時不重讀舊稿，只讀術語表與上一批的最後一個 part。一再出現的人物（含隨筆、講座的作者本人）在說明欄用「已講過：」記下稿子裡已經講過的職業、身分與大事；續寫把這些當成使用者已經知道的事，原文再提到時不當成新發現。這一項沒有機械檢查，只靠規則。
- 術語表不會只增不減：續寫開始前，說明超過大約 400 字的列先整理（`format.md` 的「整理已講過」）。上一次續寫講的那幾話逐話留著，更早的併成一兩句現況；整個篇章的結果搬到檔案最後的「前情」一節（一個篇章一行條列，不是表格，驗稿不讀）；退場的人縮成一句；沒有名詞、只用來記事的「補記」列拆掉。原文、日文稿、中文字幕、避免寫法四欄與有名詞的列不動，驗稿照舊。這一項同樣沒有機械檢查，只靠規則。
- 驗稿（`tools/ai-story check` 與播放器的 `check_story`）在缺少術語表、表格格式錯誤，或日文行／字幕用了術語表排除的寫法時不通過，並列出那幾句。原文是漢字、日文稿改用假名的名字，日文行再寫成漢字也會被擋下。僅供播放的成品書（`kind: "relay"`）不需要術語表。
- 日文行的漢字比例：日文行照一般日文小說的寫法，平常寫漢字的詞寫漢字；寫成平假名時語音認不出是哪個詞，同一個詞每句念得不一樣。驗稿（`story.py` 的 `kana_issues`）把還沒錄音、漢字佔「漢字加平假名」不到 17% 的段落退回，並列出漢字最少的三句；片假名不計，漢字加平假名不到 200 字的段落與僅供播放的成品書不檢查。書庫一般的段落在三成上下，最低 18%。已經錄音的段落不檢查；舊段落要改時，從章節面板請人物重寫並在「想改的地方」寫明只把日文行改回漢字寫法、句子與字幕不動，改到的句子會重錄。
- 舊書不主動補：還沒有術語表的書，等下次續寫（或使用者要求整理）時才從已寫的段落補上，只修驗稿列出的那幾句。只改字幕的句子不重錄，改到日文的句子只重錄那幾句；要改的句子很多時先問使用者。
- 書庫工具的 `write_file`、`edit_file` 可寫 `故事ID/glossary.md`；Antigravity 自動接續同一批原文時，提示會要求先讀術語表。

## 濃縮時前後要接得上

改編的說書稿是原文的四到六成，刪的是描寫和重複。`SKILL.md` 流程 B 規定哪些句子不能刪：

- 對話是一組的：引用了問句、要求或提議，就交代對方怎麼回（引用或一句轉述）；兩邊都不重要時整組不提。
- 她的反應加在事情講完之後，不頂掉事情本身。
- 後面要用到的事（誰為什麼害怕、為什麼改變想法、答應了什麼、拿到什麼）在它發生的地方就講到。
- 每寫完一個 part，上架前對著原文那幾話的對話看一遍，有漏就補那一兩句。

這一項沒有機械檢查，只靠規則：稿子是重述，程式對不上原文字句。已上架的段落有漏時，從章節面板請人物重寫，在「想改的地方」寫明對著原文補上漏掉的地方、其他句子原樣留著，只有新增或改到的句子會錄音。

## 書架分類

每本書的 `meta.json` 都有 `category`，決定它在書架「點的書」裡的分類。只能是 `恐怖・怪談`、`推理・懸疑`、`奇幻`、`科幻`、`戀愛`、`人情・文學`、`歷史・時代`、`日常・喜劇`、`哲學・思辨`、`隨筆・評論`、`其他` 其中一個（`其他` 給哪一類都不像或拿不準的書），五位人物共用同一份清單（`app/server/story.py` 的 `BOOK_CATEGORIES`，前端 `shelf.ts` 有同一份）；挑法寫在 `.claude/skills/ai-story/format.md`。驗稿（`tools/ai-story check` 與播放器的 `check_story`）在缺少或不在清單上時不通過。`genres` 仍是自由填寫的細項，不影響分類。

## 語音樣本與工具

合成參考檔從各人物的完整 WAV 樣本隨機抽選，按抽選順序拼接，每檔最多使用一次。目標為 100～105 秒；可用樣本合計不足 100 秒時，全數使用。取樣檔名與拼接順序記在各人物的 `voice_reference/selection.json`。

新增 WAV 後執行 `Irodori-TTS\.venv\Scripts\python.exe tools\bootstrap_project.py` 可追加統一編號並重建參考檔，保留既有角色書、書稿及 `character.json` 裡手動設定的值；重啟伺服器載入新聲音識別。

驗稿（`tools/ai-story check` 與播放器的 `check_story`）會擋下日文朗讀行裡只屬於中文的字（例如「大哥哥」的「哥」、「本喵」的「喵」），避免 TTS 用中文發音念出來；字表在 `app/server/story.py` 的 `CHINESE_ONLY`，刻意不含日文也常用的「這」「還」。

人物的口頭禪可以在 `character.json` 的 `word_limits` 設每個 part 的次數上限（例如 Claude 的 `{ "けれど": 1 }`）。驗稿會把超過上限的 part 連同那幾句列出來，由說書人改寫多出來的句子；已經錄過音的 part 不檢查，避免重錄。上限也可以寫成 `{ "limit": 次數, "hint": "怎麼改" }`，退稿訊息會改用這句說明。

GPT 另外用這組設定擋下「讀書報告腔」：`word_limits` 的「作者」每段最多 4 次（把寫的人當主角講，不轉述「作者は〜と書く」）、「ではな」每段最多 3 次（不替原作加但書，改說肯定句）；`quote_lines` 設每個 part 至少幾句帶「」的台詞（GPT 為 6），`short_lines` 設每個 part 至少幾行不到 15 個字的短行（目前沒有人物開啟：GPT 本來就偏短，設了下限會把敘述切成一串碎句）；`commas_per_sentence` 設平均每句讀點數的上限，或 `[下限, 上限]`（GPT 為 `[0.5, 1.4]`，配合一句 25～50 字的連貫敘述：讀點太多語音會一頓一頓；只設上限時 GPT 會把讀點全部拿掉，長句沒有換氣的地方，所以另設下限），退稿時列出讀點最多、或沒有讀點的長句。這三項都是滿 20 個區塊的 part 才計算，同樣不檢查已錄音的 part。對應的寫法與示範在 `characters/gpt/persona.md` 的「說故事時」。其他人物沒有開啟。句尾重複、感想間隔、原作口氣有沒有被磨平、場面結尾有沒有多一句總結，都沒有機械檢查，只靠角色書。

同一份 `character.json` 的 `short_sentence_share` 設每個 part 裡碎句的比例上限（目前只有 Grok 設 `0.25`）。驗稿把日文行依句號、問號、驚嘆號切成句子，去掉讀點與引號後不到 10 個字的算碎句；一個 part 至少有 20 句才計算，比例超過上限就不通過，並列出碎句最多的幾行，由說書人把相鄰的碎句併成有主語、有連接詞的完整句。已經錄過音的 part 同樣不檢查。沒設這個欄位的人物不檢查。

`source_share` 設改編書的長度上限（目前只有 Grok 設 `0.8`，用來擋下幾乎照原文重念的稿子，不是要求濃縮到某個比例）：整本說書稿的日文字數除以 `chapters_covered` 範圍內原文（`_sources/` 的 `ch_NNN.txt`，不計空白）的字數，超過上限就不通過，要說書人刪減濃縮。這項檢查不看有沒有錄過音；原創、僅供播放的成品書，或涵蓋的原文檔不齊時不檢查。其他人物沒有開啟這項檢查：書架上有超過比例的舊書，續寫時會被整本的比例擋下、要求重寫已經錄好的段落。

故事工具入口為 `tools/ai-story`。播放器會設定 `AI_CHARACTER`，讓檢查、預錄和小說原文下載使用該人物的書庫；手動在 Git Bash 執行時可指定，例如：

```bash
AI_CHARACTER=gpt tools/ai-story check <故事ID> --pregen
AI_CHARACTER=gpt tools/ai-story syosetu search --genre 201 --limit 5
AI_CHARACTER=gpt tools/ai-story kakuyomu search --genre sf --word ハードSF --exclude-anime --limit 5
```

なろう選書搜尋的 `--exclude-anime` 只排除已動畫化（含已宣布）的作品，書籍化、漫畫化的作品照常列入，也不設人氣上限。大型名作的簡介多半不寫動畫化，所以主要靠 `tools/anime_adapted.json` 的 ncode 清單判斷，簡介或關鍵字寫了「アニメ化」「TVアニメ」等字樣的也一併排除。清單取自日文維基百科「小説家になろう」分類下的條目：資訊框含動畫區段、屬於動畫分類，或連到「〈作品名〉 (アニメ)」條目的作品。維基百科沒有條目的動畫化作品，只能靠簡介字樣攔下。新動畫消息出來後執行 `Irodori-TTS\.venv\Scripts\python.exe tools\build_anime_list.py` 重建清單（需連網，約十幾分鐘）。

なろう工具只連小説家になろう本站的 API 與本文頁（`api.syosetu.com/novelapi`、`ncode.syosetu.com`，網址檢查拒絕其他主機），本站只有全年齡與 R15 作品，R18 作品在ノクターン等另站（`noc.syosetu.com`、`novel18.syosetu.com`），工具不連。因此なろう沒有成人過濾，「R15」「残酷な描写あり」等作者自評標籤照常推薦。

カクヨム（Kakuyomu、卡庫優姆）支援 `genres`、`search`、`info <work_id>`、`fetch <work_id> --from N --to M --out DIR`；工具只有 Python 標準函式庫相依，可用播放器的 Python 3.10。搜尋可指定 `--word`、`--genre`（單一類別）、`--order popular|weekly|published_at|last_episode_published_at`（`new`／`updated` 是新作／更新排序的別名）、`--min-chapters`、`--limit`、`--exclude <IDs>`、`--exclude-anime`。動畫化排除只檢查標題、宣傳句、簡介、標籤，沒有作品清單，可能漏掉未註明動畫化的作品。カクヨム本身不收 R18 作品，作者自評的「性描写有り」（`isSexual`，相當於なろうの R15）與殘酷、暴力描寫標記在 `search`、`info`、`fetch` 都照常列入，工具沒有分級過濾，只跳過不公開（`isPublic` 為 false）的作品。

Kakuyomu 類別代碼：`fantasy` 異世界奇幻、`action` 現代奇幻、`sf` 科幻、`love_story` 戀愛、`romance` 戀愛喜劇、`drama` 現代人情劇、`horror` 恐怖、`mystery` 推理、`nonfiction` 隨筆與非虛構、`history` 歷史／時代／傳奇、`criticism` 創作論與評論、`others` 詩／童話／其他；`genres` 同時輸出日文原名。

Kakuyomu 沒有官方 API，工具讀取頁面的 `script#__NEXT_DATA__` → `props.pageProps.__APOLLO_STATE__`。搜尋參數為 `q`、`genre_name`、`order`、`page`；結果使用 `ROOT_QUERY` 的 search connection 與結果標題連結；作品資料為 `Work:<work_id>`，作者經 `author.__ref` 取得；目錄依 `tableOfContentsV2`（或 `tableOfContents`）→ `episodeUnions` 的參照順序取公開 `Episode`。章節本文讀取 `.widget-episodeBody` 的段落，移除 ruby 的 `rt`／`rp`。來源話數與目錄不一致時回報錯誤，避免抓錯話。HTTP 僅允許 HTTPS 的 kakuyomu.jp 搜尋、作品和章節路徑，重新導向同樣檢查，請求間隔 1.5 秒，429／5xx 最多重試三次。

原文存於人物書庫的 `_sources/kakuyomu-<work_id>/`，含 `ch_NNN.txt` 與記錄 `work_id`／`fetched_range` 的 `meta.json`；說書版用 `YYYYMMDD-kakuyomu-<work_id>` 資料夾與 `kind: "kakuyomu"`。完整 source 格式見 `.claude/skills/ai-story/format.md`。播放器的原生 `kakuyomu` 工具負責設定 fetch 輸出路徑，禁止使用者傳入 `--out`／`--force`；CLI 設定 `AI_CHARACTER` 時也禁止寫出該人物書庫。使用者在創作桌寫的作品也能當原作：交稿時播放器把中文稿寫進 `_sources/cowrite-<作品ID>/`（見 `docs/cowrite.md` 的「說書版」），說書版用 `YYYYMMDD-cowrite-<作品ID>` 資料夾與 `kind: "cowrite"`，`source.work_id` 是作品 ID、`source.author` 是主筆的名字，驗稿與接續讀稿和兩站相同，不抓原文、不追連載。兩站共用上架進度與自動接續；書架顯示各自徽章，還有未講章節且 `status` 不是 `complete` 時可按「聽後續」（原作結尾的書籍化公告等非正文話數不算後續）。

原文附的圖：兩站的 `fetch` 會把本文裡的圖存到來源資料夾的 `img/ch_NNN_KK.<副檔名>`，並在原文那個位置留一行「［原文附圖：img/檔名］」（`tools/source_images.py`，兩個工具共用）。講座、評論這類文章的圖表是正文的一部分，說書人寫稿前先看圖，再用話把圖講出來；封面、插畫這類圖一句帶過或不提。

播放器顯示圖表：說書人在 part 裡單獨一行寫 `[圖:檔名]`，從下一句起播放器把那張圖顯示在畫面上，`[圖:收]`、下一張圖、`---` 或 part 結束時收起（格式見 `format.md` 的「parts/NN.txt」，顯示方式見 [播放器](player.md)）。圖是日文原圖，不翻譯，所以稿子仍要把圖講完整。驗稿（`tools/ai-story check` 與 `check_story`）會把標到的圖從來源資料夾複製到這本書的 `img/`，之後來源重抓或清掉也不影響；檔名寫錯、兩邊都找不到圖時不通過。書的 `img/` 與來源資料夾一樣不進版本庫。標記不算一句，不影響句數與語音，舊稿補標記不用重錄。看不到圖的接口不標。說書影片不顯示圖。

- 圖多半放在站外圖床（カクヨム常見 Hatena Fotolife，なろう是みてみん），所以圖片下載不受兩站本文的主機限制：只接受 HTTPS、預設連接埠、一般網域名稱（不接受 IP、localhost 與內部網域），重新導向同樣檢查；單張上限 8 MB，內容必須是 JPEG、PNG、GIF 或 WebP，一話最多存 20 張。
- 裝飾圖不留記號也不存：同一話裡重複出現的圖（引用框的引號）、短邊不到 120 px 的圖。取不到或超過張數的圖留「［原文附圖：取不到］」，說書人照前後文講並說明原文這裡附了圖。なろう的前書き、後書き沒有抓進本文時（沒加 `--with-notes`），裡面的圖也不抓。
- 已經抓過的話不會自動補圖：`fetch` 遇到既有的 `ch_NNN.txt` 直接沿用，要補圖得在命令列加 `--force` 重抓（播放器的原生工具不能帶 `--force`）。已寫好的段落也不會自動改，要用章節面板的重寫。
- 誰看得到圖：Claude Code 直接用 Read 讀圖檔；Codex CLI 用故事工具的 `view_image`（伺服器把圖縮到長邊 1568 px 以內、重新編碼後以 MCP 圖片內容回傳）。Antigravity、Grok Build 與 API 接口沒有 `view_image`，對圖檔呼叫 `read_file` 會收到「這個接口看不到圖片」，照看不到圖的規則寫。規則見 `.claude/skills/ai-story/SKILL.md` 流程 B 的「原文附的圖」。

最後更新的日子：兩站 `search`、`info` 的每部作品有 `first_published`（開始投稿的日子）、`last_updated`（最新一話公開的日子，日本時間；なろう是 API 的 `general_lastup`，カクヨム是作品的 `lastEpisodePublishedAt`）與 `days_since_update`（那天到查詢當天過了幾天，查不到日期時為 `null`；人物不一定知道今天的年份，所以由工具算）。`end` 的 `ongoing` 只表示作者沒有標完結：`SKILL.md` 流程 B 與 `chat-mode.md` 規定 `days_since_update` 在 365 以上的連載當成停更介紹，推薦小卡寫「停更」。`fetch` 寫的來源 `meta.json` 留 `first_published` 與 `last_updated`（抓原文當天的值），不留天數。這一項沒有機械檢查，只靠規則。讀後討論的提示另外由伺服器讀，見 [模式](modes.md) 的「原作連載狀態」。

追連載：`meta.json` 的 `total_chapters` 是寫稿當時的話數，講到當時最新一話的連載在書架上會沒有「聽後續」。伺服器（`app/server/serials.py`）啟動時與之後每 10 分鐘巡一次各人物書架，對「已講到已知最後一話、`status` 不是 `complete`」的なろう／カクヨム書，用 `tools/syosetu.py`／`tools/kakuyomu.py` 的 `info` 問來源目前的公開話數，同一本至少隔 2 小時才再問（失敗也算一次）。結果存在該人物的 `stories/_talk/serials.json`，不改 `meta.json`；書架與播放器拿到的 `source.total_chapters` 會換成問到的數字，直到 `meta.json` 之後被重新寫過（續寫時說書人照來源填新的話數）。還有未講話數的書與 `complete` 的書不問；完結後原作又加番外的情況不會自動出現「聽後續」。
