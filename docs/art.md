# 立繪與素材

手修 PSD、重建立繪與各人物的更新入口。

## 手修素材與更新

每位人物的 PSD 各自處理：`character.json` 的 `psd` 指定用哪一個檔，畫布尺寸以 PSD 本身為準（寬度可依構圖加寬；舞台高度等於 PSD 的 2040 像素，所有人物用同一個像素比例顯示。比 2040 高的畫布上緣對齊舞台上緣，多出來的部分在畫面底部以下，所以加高畫布要往下加，人物的頭照她和其他人並排比較時的位置畫），表情也只用該 PSD 裡畫了的。重建工具依 PSD 內容自動分兩種格式：

**手繪版**（Claude 的 `claude_fix_template_v3.psd`、DeepSeek 的 `deepseek_fix_template_v3.psd` 與 Gemini 的 `gemini_fix_template_v3.psd`，皆為 1400 × 2040；GPT 的 `gpt_fix_template_v3.psd` 與 Grok 的 `grok_fix_template_v3.psd` 為 1400 × 2240，下方多畫 200 像素）：表情是 `head` 裡的 `face_<表情>` 群組，放在臉部底圖與頭髮之間，所有表情共用第一個 `face_` 群組在圖層順序中的位置。

- 必備 `face_neutral`（中立臉，對應播放器的 idle），其中要有 `eye_open` 與 `mouth_close`。
- 每個表情內：`mouth` 群組放 `mouth_close`／`mouth_open`（可加 `mouth_half`）；`eye` 群組放 `eye_base`（眼白、眼珠、反光）與 `eye_open`／`eye_half`／`eye_close`；`brow`（或 `eyebrow`）群組放眉毛。半開與睜眼疊在 `eye_base` 上，閉眼不顯示 `eye_base`。沒有 `mouth`／`eye` 群組時，這些狀態直接放在表情群組下也可以（DeepSeek 的畫法），狀態本身可以是圖層或群組。
- 表情群組裡其餘的圖層或群組（例如 `cold_sweat` 冷汗）是該表情專屬的附加物，只在那個表情出現，疊在眉毛之上。放在 `eye` 群組裡、名稱不是 `eye_` 開頭的圖層或群組（例如 `tear` 眼淚）也一樣，眨眼時留在原位。
- 只畫了 `eye_close`、沒有 `eye_open` 的表情（瞇眼笑）整個表情都閉著眼，不眨眼。
- 圖層名以 `_l`／`_r` 結尾的分到左眼／右眼（眉毛同理），其餘歸左邊。眼睛的圖層只要有一個沒有 `_l`／`_r` 結尾，或同一個群組裡有兩個同名圖層（兩隻眼睛都叫 `eyewhite_r`），這位人物的兩隻眼睛就照 PSD 的圖層順序合成一張，不分左右。眉毛要分成 `_l`／`_r` 兩個圖層：缺的那一邊會借中立臉的眉毛，兩條畫在同一層時右邊就會疊上中立臉的右眉。
- 表情名稱照抄成播放器表情；`neutral` 視為 idle，`awkard` 視為 awkward，`mouth_cloth` 視為 `mouth_close`；`face_` 後面多打的底線（`face__awkard`）會忽略。
- 有自己 `mouth_open` 的表情說話時用自己的嘴型，沒有的用中立臉的嘴；`eye_half` 只用在眨眼，不會拿來當任何表情的睜眼：每個表情眨眼都是半開 → 閉 → 半開 → 回到自己的睜眼，表情自己沒畫 `eye_half`／`eye_close` 的就借中立臉的。播放器在中立時也持續播放中立臉，眨眼與說話結束後眼睛、嘴巴都回到當下表情。表情在眨眼或說話途中切換時，眨眼與嘴型當下就換成新表情的圖接著做完，不會露出上一個表情的眼睛或嘴。
- 口型跟著音節開合，不是只看音量大小：每個音節變大聲時張嘴，音節之間音量下降時閉上，開合各至少維持幾格，不會閃爍。張嘴圖掛在自己的骨頭上，依音量伸縮（小聲約 6 成高）：播放器載入時從圖上找出左右嘴角（線條最外側的深色像素），只沿著與嘴角連線垂直的方向縮放，兩個嘴角固定不動，斜的或彎的嘴也不會上下滑。所以 PSD 裡張嘴和閉嘴只要嘴角對齊即可。小聲時的高度在 `app/web/src/stage.ts` 的 `MOUTH_MIN_HEIGHT`，改完要重新建置播放器。所以 `mouth_half` 可以不畫；有畫半開的人物，小聲時用半開，大聲時才用張嘴。畫了半開但不想用的人物在 `character.json` 設 `"mouth_half": false`，重建時不匯出半開，說話只用張嘴伸縮（DeepSeek 與 Gemini 目前這樣設）。
- 群組與狀態圖層的顯示／隱藏不影響匯出，但狀態群組內被隱藏的圖層不匯出（整個狀態的圖層全都被個別隱藏時視為整組關掉，全部匯出，例如 Gemini 中立臉與 smile 的張嘴）；其他隱藏圖層（含頂層隱藏的底圖）也不匯出。圖層遮罩會套用；色彩增值（multiply）圖層會先和同一群組裡它底下的圖層算好再匯出（例如臉頰的紅暈線），所以要和它疊的底圖放在同一個群組；剪裁遮色片、其他混合模式與圖層不透明度不支援。
- PSD 最底下那一層若叫 `fill`（墊底的純色底），不論顯示或隱藏都不匯出，存檔前不用手動關掉；五份手繪 PSD 目前都是這樣。其他顯示中但不該匯出的圖層或群組列在 `character.json` 的 `skip`，寫圖層路徑，例如 `"skip": ["body/guide"]`。
- Claude 目前有 neutral、smile、angry、awkward（`face_awkard`）、unhappy、crying（眼角帶淚珠）。中立臉有半開與閉眼，可眨眼；awkward 有自己的半開，crying 有自己的半開與閉眼；每個表情都有自己的張嘴。
- DeepSeek 目前有 neutral、smile、happy（閉眼笑）、surprise、awkward（眼睛看旁邊）、fear（帶冷汗）、angry、unhappy，每個表情都有自己的閉嘴、半開與張嘴（半開目前不匯出）；中立臉有半開與閉眼，awkward 有自己的半開眼。眼睛不分左右，眉毛每個表情都分左右。think 用 `"faces": {"think": {"eye": "awkward"}}` 組出來（看旁邊的眼睛配中立臉的嘴）。
- GPT 目前有 neutral、smile、playful、curious（眼睛裡有星形亮點 `shine`）、think（`face__think`，眼睛看旁邊）、awkward（`face__awkard`，眼睛看旁邊）、angry、unhappy、crying（眼角帶淚珠，`tear` 群組直接放在表情群組下），每個表情都有自己的閉嘴與張嘴，沒有畫半開的嘴；smile、playful 只畫了睜眼，眨眼借中立臉的半開與閉眼，think 借中立臉的閉眼，其餘表情有自己的半開與閉眼。curious 的 `shine` 圖層沒有 `_l`／`_r` 結尾，所以眼睛不分左右；眉毛每個表情都分左右。think 是畫好的，不用 `faces` 組。
- Gemini 目前有 neutral、smile、playful、curious（眼睛裡有星形亮點）、think（眼睛看旁邊）、awkward（`face_awkard`，眼睛看旁邊）、angry、unhappy、crying（眼角帶淚珠，`tear` 群組直接放在表情群組下），每個表情都有自己的閉嘴、半開與張嘴（半開目前不匯出）；中立臉有半開與閉眼，think、awkward 有自己的半開眼。閉眼的圖層沒有分左右，所以眼睛不分左右；眉毛每個表情都分左右。think 是畫好的，不用 `faces` 組。
- Grok 目前有 neutral、smile、curious（眼睛睜得比較大）、think、awkward（`face_awkard`）、angry、unhappy、crying（眼角帶淚珠，`tear` 群組直接放在表情群組下），每個表情都有自己的閉嘴與張嘴，沒有畫半開的嘴；中立臉有半開與閉眼，think、awkward、angry 有自己的半開眼。眼睛、眉毛都分左右。think 是畫好的，不用 `faces` 組。angry 的 PSD 存檔時顯示的是 `eye_half`（瞇眼瞪人），但依上面的規則半開只用在眨眼，所以播放器裡 angry 睜眼用的是 `eye_open`。
- 沒畫的表情可以在 `character.json` 的 `faces` 用畫好的部位組出來，例如 `"faces": {"think": {"eye": "smile"}}` 產生 `face_think`：眼睛用 smile、嘴與眉毛用中立臉（可借 `eye`、`mouth`、`brow`，沒寫的部位用中立臉）。借來的嘴有自己的張嘴時用它說話，眨眼規則同上。Claude 目前用這個方式組出 think。
- 頭髮與飾品的輕微擺動列在 `character.json` 的 `sway`：鍵是圖層路徑（群組／圖層，例如 `head/hair/bangs`；同一路徑有兩個圖層時用 `#1`、`#2` 區分），值是擺動角度（度），或 `{"angle": 4, "parent": "head/hair accessories/ribbon"}` 讓部件掛在另一個擺動部件下、慢半拍跟著動。每個部件一根骨頭，掛點自動取圖層最上緣那一條像素的中心，待機時以 3 或 4 秒為週期、各自錯開相位來回擺動（待機循環 12 秒）。整片旋轉，所以大片圖層（瀏海）角度要很小。掛點不在最上緣的部件（從根部往上長的呆毛、尾巴，或以中心為軸的蝴蝶結）加上 `"pivot": [x, y]` 指定掛點，單位是 PSD 像素，例如 `{"angle": 3, "pivot": [668, 168]}`；掛點要選在被其他圖層蓋住的地方，轉動時才不會露出斷面。路徑也可以寫群組（例如色塊 `c` 與線稿 `line` 分兩層畫的部件）：群組裡的圖層全部掛在同一根骨頭上一起動；列在它裡面的部件預設掛在這個群組下，不用另外寫 `parent`。Claude 目前擺動兩側頭髮、瀏海、蝴蝶結與其下的白緞帶和流蘇、耳環、領帶、腰間的橘色緞帶、垂墜、鍊子與圓環。DeepSeek 目前擺動兩側頭髮、瀏海、呆毛（3 度，根部藏在頭飾下）、頭上的藍色蝴蝶結、尾巴（1.5 度，根部藏在裙子後）、領結垂下的緞帶、腰後白色蝴蝶結的垂帶、圍裙，以及舉起的右手（0.8 度，手腕藏在袖口裡）；兩邊的鰭耳 `ear_l`、`ear_r` 各擺 1.5 度，根部藏在頭髮下。GPT 目前擺動兩側頭髮、瀏海、呆毛（3 度，根部藏在瀏海下）、髮飾垂下的流蘇、兩片翅膀（各 1.5 度，根部藏在頭髮與袖子後）、尾巴（1 度，根部藏在裙子後）、兩邊手環的流蘇、兩邊垂下的袖子與袖子後片、裙子後片，以及腰繩上的四條流蘇。Gemini 目前擺動兩邊貓耳（各 1.5 度，根部藏在頭髮下）、呆毛（3 度，根部藏在瀏海下）、瀏海與瀏海上那一綹、兩側頭髮、臉旁垂下的兩束長髮、兩邊耳環、兩邊垂下的袖子（掛點在手腕）、裙子後片與白色荷葉裙（掛點在腰，藏在前片下），以及尾巴：最底層的 `tail` 群組整組擺 1 度（根部藏在後髮後），尾端的蝴蝶結 `tail/ribbon` 掛在尾巴上再擺 1 度，兩片蝴蝶結 `tail/ribbon/ribbon_l`、`ribbon_r` 各 1.5 度，垂下的兩條緞帶 `tail/ribbon_l`、`tail/ribbon_r` 掛在蝴蝶結下各 2.5 度，掛點都在中央的結底下。Grok 目前擺動兩條雙馬尾（各 0.4 度，掛點藏在兩邊的黑色蝴蝶結下）、呆毛（3 度，根部藏在瀏海下）、瀏海、兩側頭髮、領口胸針下的兩條緞帶（各 2 度）與金色墜飾（2.5 度，掛點都在胸針底下），以及裙底的紅色襯裙（0.3 度）；握著權杖的左手、捏著裙襬的右手與兩邊袖子和手、權杖、裙子互相交疊，腰間的鍊子兩端接在不動的金飾上，黑裙的金邊與花紋另外畫在 `gold edge`、`pattern`，這些都不擺動。Gemini 衣服的金邊整件畫在同一層 `gold_accessories_edge`，所以帶金邊的前片紫裙與上衣不擺動；要讓它們動，金邊得拆到各自的布料圖層旁。
- 人物身邊的小夥伴（GPT 手上的雲）設在 `character.json` 的 `pet`：`{"group": "cloud", "float": 10, "wink": "r"}`。`group` 是它自己的群組路徑，整組掛在一根骨頭上，待機時以 4 秒為週期上下飄，`float` 是上下總幅度（PSD 像素）。群組裡名為 `eye_open_l`／`eye_half_l`／`eye_close_l`／`eye_wink_l`（與 `_r`）的圖層是它的眼睛，顯示／隱藏不影響匯出，其餘顯示中的圖層是身體。它照自己的節奏眨眼（半開 → 閉 → 半開 → 睜開），和人物的眨眼互不相干。`wink` 指定用哪一隻眼睛做 wink（另一隻維持睜開）：人物收到 playful 時，不論她自己有沒有 playful 臉，夥伴都立刻 wink 一下（約 1 秒），playful 持續期間它的眨眼也都換成 wink。GPT 的 playful 臉兩眼都睜著，wink 由雲來做。
- 頭部的輕微晃動設在 `character.json` 的 `head`：`layers` 列出跟著頭動的群組或圖層，`except` 列出其中留在身體上的部分，`pivot` 是頭轉動所繞的圖層（取它最下緣那一條像素的中心，用臉的膚色圖層就是下巴，下巴不會離開脖子），`neck` 是脖子圖層（從它最下緣的中心彎，分走 35% 的傾斜角，頭再疊上其餘 65%），`angle` 是最大傾斜角（度）。待機時以 6 秒與 4 秒兩個週期疊加左右輕擺，同樣是 12 秒一循環。頭上的 `sway` 部件與表情都掛在頭上一起動。Claude 目前用 `"layers": ["back hair", "head"]`、`"pivot": "head/head/head"`、`"neck": "body/cloth/neck"`、`"angle": 0.5`；拿書的左手分兩段：上臂袖子在 `body/cloth/arm_l`，書、左手與前後袖口在最上層的 `hand_l` 群組，都留在身體上。DeepSeek 用 `"layers": ["backhair", "head"]`、`"pivot": "head/head/face"`、`"neck": "body/cloth/neck"`、`"angle": 0.5`；尾巴在最底層的 `tail` 群組，留在身體上。GPT 用 `"layers": ["back hair", "head"]`（龍角在 head 群組裡，跟著頭動）、`"pivot": "head/head/head"`、`"neck": "body/cloth/collar/neck"`、`"angle": 0.5`；摸頭髮的左手在最上層的 `hand_l` 群組，留在身體上；尾巴在 `tail` 群組，同樣留在身體上。Gemini 用 `"layers": ["back hair", "head"]`（貓耳與星形髮飾在 head 群組裡，跟著頭動）、`"pivot": "head/head/head/face"`、`"neck": "body/body/neck"`、`"angle": 0.5`；指著臉頰的左手在最上層的 `hand_l` 群組，留在身體上；尾巴在 `tail` 群組，同樣留在身體上。Grok 用 `"layers": ["back hair", "head"]`（雙馬尾、蝴蝶結、皇冠與呆毛都在 `back hair` 群組裡，跟著頭動）、`"pivot": "head/head/head"`、`"neck": "body/collar/neck"`、`"angle": 0.5`；權杖在 `objects` 群組，握著它的手指在最上層的 `hand_l` 群組，都留在身體上。
- 圖層名稱用英文：路徑要寫進 `character.json`，中文名稱也會變成骨頭與貼圖名稱的一部分。

**產生版**（1018 × 2040，目前沒有人物使用；重建工具仍認得這種格式）：包含 `hair_back`、`body`、`head`、隱藏的 `reference` 與 `guides` 群組，表情放在 `head/emotion_face/<表情>`、眉毛在 `head/emotion_brow/brow_<表情>`，表情固定為 idle、smile、happy、playful、unhappy、crying、angry、surprise、flabbergasted、worry、nervous、fear、expressionless；眼睛有 open／half／closed，嘴型有 closed／half／open。手修時維持既有群組與狀態名稱，使用一般混合模式與 100% 圖層不透明度；一般 body／head 圖層可以新增。

播放器的情緒標籤依序找該人物有的表情，都沒有就用中立臉：例如 happy → happy、smile；sad → unhappy、crying、worry；awkward → awkward、worry、nervous；fear → fear、nervous、worry、awkward（完整對照在 `app/web/src/stage.ts` 的 `EMOTIONS`）。think 只找 think 臉，沒有就維持中立臉。所以 Claude 的 nervous、worry、fear 都會用 awkward 臉，happy 用 smile，crying 用自己的哭臉（sad 仍用 unhappy），think 用組出來的 think 臉；surprise 與 expressionless 沒有對應的臉，維持中立臉。DeepSeek 的 happy、surprise、fear 用自己的臉，sad、crying 用 unhappy，nervous、worry 用 awkward，playful、curious 用 smile；expressionless 維持中立臉。GPT 的 playful（雲同時 wink）、curious、think、angry 用自己的臉，happy 用 smile，sad 用 unhappy，crying 用自己的哭臉，nervous、worry、fear、flabbergasted 用 awkward；surprise 與 expressionless 維持中立臉。Gemini 的 playful、curious、think、angry 用自己的臉，happy 用 smile，sad 用 unhappy，crying 用自己的哭臉，nervous、worry、fear、flabbergasted 用 awkward；surprise 與 expressionless 維持中立臉。Grok 的 curious、think、angry 用自己的臉，happy、playful 用 smile，sad 用 unhappy，crying 用自己的哭臉，nervous、worry、fear、flabbergasted 用 awkward；surprise 與 expressionless 維持中立臉。curious 先找 curious 臉，沒有的人物用 smile。情緒只換臉，身體不轉動；身體只有待機時上下 2px 的呼吸起伏，另外就是 `head` 的頭部輕擺與 `sway` 列出的部件擺動。

存好 PSD 後，雙擊對應人物的更新工具。

- Claude → `Update-Claude-Art.cmd`
- DeepSeek → `Update-DeepSeek-Art.cmd`
- Gemini → `Update-Gemini-Art.cmd`
- GPT → `Update-GPT-Art.cmd`
- Grok → `Update-Grok-Art.cmd`

每個工具只讀取該人物的 `character.json` 指定的 PSD，並重建她自己的 `spine_rig/`。PSD 手修檔會保留。更新後重新整理播放器即可看到新立繪。

在 PowerShell 執行 `.\Update-DeepSeek-Art.cmd -Watch` 可持續監看 DeepSeek 的 PSD，存檔後自動重建。五個工具都支援 `-Watch`，按 Ctrl+C 停止監看。

人物的 `character.json` 設 `"stage": "rig"` 時播放器載入 Spine 動畫（表情、眨眼與口型），五位人物目前都是；沒有這一行的人物（含一起聽的客人）顯示靜態立繪 `setup_reference.png`，沒有表情、眨眼與口型。圖比預設舞台（660 : 1020）寬時，舞台依圖的比例加寬，人物高度不變。人物的大小與高低用 `character.json` 的兩個設定調，當主人或客人都一樣：`"height"` 是等比例縮放（預設 1，以畫面底部為基準縮放，臉也跟著變大變小）；`"drop"` 是往下移的 PSD 像素數（預設 0），大小不變，超出的部分落在畫面底部以下，只對動態立繪有效。目前 Claude 是 `height` 1.00、`drop` 0，DeepSeek 是 0.96、30，Gemini 是預設的 1、0，GPT 是 1.02、0，Grok 是 1、0。`"stage"`、`"height"`、`"drop"` 每次載入立繪時都重新讀 `character.json`，存檔後重新整理播放器就看得到，不用重啟伺服器；`character.json` 的其他設定仍在伺服器啟動時讀取。超過一張 2048 × 4096 atlas 時自動分頁（`character_2.png`…）。立繪、房間均使用內建 image_gen 生成，原始人物圖只作參考。白天房間顯示時間為本機 6:00–17:00，其餘時間顯示關窗簾的夜間版。「設定 → 固定房間的日夜」打開後，房間固定為旁邊選的白天或夜晚，不再隨時鐘切換；關掉就回到照時鐘。開關打開的當下先鎖住當時的房間，不會突然換景；開關關著時直接點「白天」或「夜晚」也會順便打開。這個設定跟著人物各自儲存（`ai-settings-<人物>` 的 `forceTime`、`forcedTime`），只影響房間畫面，開場句、問候與 AI 收到的時間仍照真實時鐘。
