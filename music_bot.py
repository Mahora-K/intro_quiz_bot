"""Discord イントロクイズBot

使い方:
  1. pip install -r requirements.txt
  2. ffmpeg をシステムにインストールしておく
  3. 環境変数 DISCORD_TOKEN (または .env) にBotトークンを設定
  4. python music_bot.py
  5. Discord上で
       /playlist_load url:<YouTube再生リストURL>
       /quiz start rounds:10 clip_seconds:15 answer_seconds:20
     を実行（ボイスチャンネルに参加した状態で）
"""

import asyncio
import difflib
import os
import random
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

import discord
import yt_dlp
from discord import app_commands
from discord.ext import commands

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

DISCORD_TOKEN = os.environ.get("DISCORD_TOKEN")
FFMPEG_PATH = os.environ.get("FFMPEG_PATH", "ffmpeg")

YDL_FLAT_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "extract_flat": "in_playlist",
    "skip_download": True,
    "ignoreerrors": True,
    "playlistend": 3000,
    # YouTubeのプレイリストページ(webpage)経由だとページネーションのcontinuationが
    # 途中(実測で100件前後)で途切れてしまうため、API(browse)を直接叩かせて全件取得する
    "extractor_args": {"youtubetab": {"skip": ["webpage"]}},
    "js_runtimes": {"node": {}},
}

YDL_TRACK_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "format": "bestaudio/best",
    "noplaylist": True,
    "skip_download": True,
    "default_search": "auto",
    "js_runtimes": {"node": {}},
}

FFMPEG_RECONNECT_OPTS = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"

# 「」『』は日本語タイトルで曲名そのものを囲む引用符として使われることが多いため、
# マークだけ外して中身は残す。()[]{}【】はMV/公式タグ等のノイズとして中身ごと除去する。
QUOTE_BRACKETS = re.compile(r"[『「]([^』」]*)[』」]")
NOISE_BRACKETS = re.compile(r"[\(\[\{【][^\)\]\}】]*[\)\]\}】]")
NOISE_WORDS = [
    "official music video", "official video", "official audio", "official",
    "music video", "lyric video", "lyrics", "mv", "pv", "audio",
    "full version", "full ver", "ver.", "version", "hd", "4k",
]
NON_WORD = re.compile(r"[^\w\s]", re.UNICODE)
MULTI_SPACE = re.compile(r"\s+")


def normalize_title(text: str) -> str:
    text = text.lower()
    text = QUOTE_BRACKETS.sub(r" \1 ", text)
    text = NOISE_BRACKETS.sub(" ", text)
    for word in NOISE_WORDS:
        text = text.replace(word, " ")
    text = NON_WORD.sub(" ", text)
    text = MULTI_SPACE.sub(" ", text).strip()
    return text


def is_correct_guess(guess: str, title: str, threshold: float = 0.82) -> bool:
    g = normalize_title(guess)
    t = normalize_title(title)
    if not g:
        return False
    if g == t or g in t.split():
        return True
    if len(g) < 2:
        return False
    if g in t or t in g:
        return True
    return difflib.SequenceMatcher(None, g, t).ratio() >= threshold


@dataclass
class Track:
    id: str
    title: str

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.id}"


@dataclass
class QuizState:
    text_channel_id: int
    rounds: int
    clip_seconds: int
    answer_seconds: int
    scores: Dict[int, int] = field(default_factory=dict)
    used_track_ids: Set[str] = field(default_factory=set)
    active: bool = True
    current_title: str = ""
    correct_event: asyncio.Event = field(default_factory=asyncio.Event)
    correct_user_id: Optional[int] = None
    task: Optional[asyncio.Task] = None


class GuildData:
    def __init__(self):
        self.playlist: List[Track] = []
        self.quiz: Optional[QuizState] = None


intents = discord.Intents.default()
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents)
guild_data: Dict[int, GuildData] = {}


def get_guild_data(guild_id: int) -> GuildData:
    if guild_id not in guild_data:
        guild_data[guild_id] = GuildData()
    return guild_data[guild_id]


async def extract_playlist(url: str) -> List[Track]:
    def _extract():
        with yt_dlp.YoutubeDL(YDL_FLAT_OPTS) as ydl:
            info = ydl.extract_info(url, download=False)
            entries = info.get("entries") or []
            tracks = []
            for entry in entries:
                if not entry:
                    continue
                video_id = entry.get("id")
                title = entry.get("title")
                if video_id and title:
                    tracks.append(Track(id=video_id, title=title))
            return tracks

    return await asyncio.get_event_loop().run_in_executor(None, _extract)


async def resolve_stream(track: Track) -> Tuple[Optional[str], float]:
    def _resolve():
        with yt_dlp.YoutubeDL(YDL_TRACK_OPTS) as ydl:
            info = ydl.extract_info(track.url, download=False)
            return info.get("url"), info.get("duration") or 0

    return await asyncio.get_event_loop().run_in_executor(None, _resolve)


quiz_group = app_commands.Group(name="quiz", description="イントロクイズ関連コマンド")


@bot.tree.command(name="playlist_load", description="YouTube再生リストを読み込みます")
@app_commands.describe(url="YouTubeの再生リストURL")
async def playlist_load(interaction: discord.Interaction, url: str):
    await interaction.response.defer(thinking=True)
    try:
        tracks = await extract_playlist(url)
    except Exception as e:
        await interaction.followup.send(f"再生リストの読み込みに失敗しました: {e}")
        return
    if not tracks:
        await interaction.followup.send("再生リストから曲を取得できませんでした。")
        return
    data = get_guild_data(interaction.guild_id)
    data.playlist = tracks
    await interaction.followup.send(
        f"{len(tracks)}曲を読み込みました。`/quiz start` でクイズを開始できます。"
    )


@quiz_group.command(name="start", description="イントロクイズを開始します")
@app_commands.describe(
    rounds="出題数 (デフォルト10)",
    clip_seconds="イントロ再生時間・秒 (デフォルト15)",
    answer_seconds="解答受付時間・秒 (デフォルト20)",
)
async def quiz_start(
    interaction: discord.Interaction,
    rounds: app_commands.Range[int, 1, 50] = 10,
    clip_seconds: app_commands.Range[int, 3, 60] = 15,
    answer_seconds: app_commands.Range[int, 5, 60] = 20,
):
    data = get_guild_data(interaction.guild_id)
    if not data.playlist:
        await interaction.response.send_message(
            "先に `/playlist_load` で再生リストを読み込んでください。"
        )
        return
    if data.quiz and data.quiz.active:
        await interaction.response.send_message("既にクイズが進行中です。")
        return
    if interaction.user.voice is None or interaction.user.voice.channel is None:
        await interaction.response.send_message("先にボイスチャンネルに参加してください。")
        return

    voice_channel = interaction.user.voice.channel
    actual_rounds = min(rounds, len(data.playlist))
    await interaction.response.send_message(
        f"クイズを開始します！ {actual_rounds}問 / イントロ{clip_seconds}秒 / 解答{answer_seconds}秒"
    )

    voice_client = interaction.guild.voice_client
    if voice_client is None:
        voice_client = await voice_channel.connect()
    elif voice_client.channel != voice_channel:
        await voice_client.move_to(voice_channel)

    quiz = QuizState(
        text_channel_id=interaction.channel_id,
        rounds=actual_rounds,
        clip_seconds=clip_seconds,
        answer_seconds=answer_seconds,
    )
    data.quiz = quiz
    quiz.task = asyncio.create_task(run_quiz(interaction.guild, data, interaction.channel))


async def run_quiz(guild: discord.Guild, data: GuildData, text_channel: discord.abc.Messageable):
    quiz = data.quiz
    voice_client = guild.voice_client
    try:
        for round_num in range(1, quiz.rounds + 1):
            if not quiz.active:
                break
            remaining = [t for t in data.playlist if t.id not in quiz.used_track_ids]
            if not remaining:
                await text_channel.send("再生リストの曲を出し切りました。")
                break
            track = random.choice(remaining)
            quiz.used_track_ids.add(track.id)

            try:
                stream_url, duration = await resolve_stream(track)
            except Exception:
                await text_channel.send(f"曲の取得に失敗したためスキップします。（{track.title}）")
                continue
            if not stream_url:
                continue

            max_start = max(0, int(duration) - quiz.clip_seconds - 1) if duration else 0
            start = random.randint(0, max_start) if max_start > 0 else 0

            quiz.current_title = track.title
            quiz.correct_event = asyncio.Event()
            quiz.correct_user_id = None

            source = discord.FFmpegPCMAudio(
                stream_url,
                executable=FFMPEG_PATH,
                before_options=f"{FFMPEG_RECONNECT_OPTS} -ss {start}",
                options=f"-t {quiz.clip_seconds} -vn",
            )
            voice_client.play(source)

            await text_channel.send(f"**第{round_num}問** イントロを再生します...")

            try:
                await asyncio.wait_for(quiz.correct_event.wait(), timeout=quiz.answer_seconds)
            except asyncio.TimeoutError:
                pass

            if voice_client.is_playing():
                voice_client.stop()

            if quiz.correct_user_id:
                quiz.scores[quiz.correct_user_id] = quiz.scores.get(quiz.correct_user_id, 0) + 1
                member = guild.get_member(quiz.correct_user_id)
                name = member.display_name if member else "誰か"
                await text_channel.send(f"正解！ **{track.title}** ({name} +1pt)")
            else:
                await text_channel.send(f"タイムアップ！ 正解は **{track.title}** でした。")

            await asyncio.sleep(3)

        await announce_scores(text_channel, quiz)
    finally:
        quiz.active = False
        if voice_client and voice_client.is_connected():
            await voice_client.disconnect()


async def announce_scores(text_channel: discord.abc.Messageable, quiz: QuizState):
    if not quiz.scores:
        await text_channel.send("クイズ終了！ 正解者はいませんでした。")
        return
    ranking = sorted(quiz.scores.items(), key=lambda kv: kv[1], reverse=True)
    lines = ["クイズ終了！ 結果発表:"]
    for i, (user_id, score) in enumerate(ranking, start=1):
        lines.append(f"{i}. <@{user_id}> - {score}pt")
    await text_channel.send("\n".join(lines))


@quiz_group.command(name="stop", description="進行中のクイズを終了します")
async def quiz_stop(interaction: discord.Interaction):
    data = get_guild_data(interaction.guild_id)
    if not data.quiz or not data.quiz.active:
        await interaction.response.send_message("進行中のクイズはありません。")
        return
    data.quiz.active = False
    data.quiz.correct_event.set()
    await interaction.response.send_message("クイズを終了します。")


@quiz_group.command(name="score", description="現在のスコアを表示します")
async def quiz_score(interaction: discord.Interaction):
    data = get_guild_data(interaction.guild_id)
    if not data.quiz:
        await interaction.response.send_message("クイズはまだ開始されていません。")
        return
    if not data.quiz.scores:
        await interaction.response.send_message("まだ正解者はいません。")
        return
    ranking = sorted(data.quiz.scores.items(), key=lambda kv: kv[1], reverse=True)
    lines = [f"{i}. <@{uid}> - {score}pt" for i, (uid, score) in enumerate(ranking, start=1)]
    await interaction.response.send_message("\n".join(lines))


bot.tree.add_command(quiz_group)


@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f"Logged in as {bot.user}")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or message.guild is None:
        return
    data = guild_data.get(message.guild.id)
    if not data or not data.quiz or not data.quiz.active:
        return
    quiz = data.quiz
    if message.channel.id != quiz.text_channel_id:
        return
    if quiz.correct_event.is_set():
        return
    if is_correct_guess(message.content, quiz.current_title):
        quiz.correct_user_id = message.author.id
        quiz.correct_event.set()
        try:
            await message.add_reaction("✅")
        except discord.HTTPException:
            pass


if __name__ == "__main__":
    if not DISCORD_TOKEN:
        raise SystemExit("環境変数 DISCORD_TOKEN が設定されていません。")
    bot.run(DISCORD_TOKEN)
