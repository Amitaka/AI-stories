# 語音

公開版不附語音。這個資料夾是空的時候，DeepSeek 只顯示字幕：每一句照日文長度停一段時間，其餘功能照常。

要讓她開口說話，把一段參考音訊放在這裡，檔名照 `character.json` 的 `voice` 欄位：

```text
characters/deepseek/voice_reference/deepseek_reference.wav
```

- 格式：WAV（也接受 flac、mp3、ogg、opus、m4a、aac、aiff）。一個人、清楚、沒有背景音樂的日文語音。
- 長度：幾秒到幾十秒就夠，全部參考音訊加起來不能超過模型的上限（Irodori-TTS-v4.1-Small 約 100 秒出頭）。
- `voice` 也可以指向一個資料夾，裡面所有音訊都會當成參考。
- 放好後重新啟動播放器。換了參考音訊，之前錄好的句子會留在舊的資料夾，新的重新錄。
- 請只使用你有權使用的聲音：自己錄的、取得授權的，或授權條款允許這種用途的素材。

細節見 `docs/characters.md` 的「語音」。
