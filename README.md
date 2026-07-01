# Discord イントロクイズ Bot

YouTube再生リストから曲を読み込み、Discordのボイスチャンネルでイントロクイズを開催するBotです。

## 機能

- `/playlist_load` : YouTube再生リストを読み込み
- `/quiz start` : イントロクイズを開始（出題数・イントロ再生秒数・解答受付秒数を指定可能）
- `/quiz stop` : 進行中のクイズを終了
- `/quiz score` : 現在のスコアを表示

## 必要環境

- Python 3.10+
- [ffmpeg](https://ffmpeg.org/)（システムにインストールし、PATHが通っていること）

## セットアップ

1. 依存パッケージをインストール
   ```
   pip install -r requirements.txt
   ```
2. Discord Developer Portalでのアプリ／Bot設定
   1. [Discord Developer Portal](https://discord.com/developers/applications) にアクセスし、「New Application」から新しいアプリケーションを作成
   2. 左メニューの「Bot」からBotを追加し、「Reset Token」でBotトークンを発行（後述の`.env`で使用）
   3. 同じ「Bot」画面の「Privileged Gateway Intents」で **MESSAGE CONTENT INTENT** を有効化（本Botはメッセージ本文を解答判定に使用するため必須）
   4. 左メニューの「OAuth2」→「URL Generator」で、SCOPESに `bot`・`applications.commands` を、BOT PERMISSIONSに `Send Messages` `Connect` `Speak` などボイスチャンネル参加・発言に必要な権限を選択し、生成されたURLからBotを対象サーバーに招待
3. `.env` ファイルをプロジェクトルートに作成し、Botトークンを設定
   ```
   DISCORD_TOKEN=あなたのBotトークン
   ```
   （必要に応じて `FFMPEG_PATH` でffmpeg実行ファイルのパスを指定可能）
4. Botを起動
   ```
   python music_bot.py
   ```

## 使い方

1. Discordサーバーにボイスチャンネルとして参加した状態で `/playlist_load url:<YouTube再生リストURL>` を実行
2. `/quiz start rounds:10 clip_seconds:15 answer_seconds:20` でクイズを開始
3. テキストチャンネルに曲名（部分一致・表記ゆれ許容）を投稿して解答
4. 全問終了後、スコアランキングが自動表示される（`/quiz score` でも確認可能）

## 注意事項

- `.env` はGit管理対象外です（`.gitignore` で除外済み）。トークンを直接コミットしないよう注意してください。
- 著作権上、再生リストの利用は自己責任・非公開サーバーでの利用を推奨します。
