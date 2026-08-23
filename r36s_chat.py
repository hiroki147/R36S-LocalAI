#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R36S 用: フルスクリーン日本語チャット GUI (pygame + ローカル llama.cpp)."""

import argparse
import os
import queue
import re
import subprocess
import threading
import time
import traceback

import pygame


# ---------------------------------------------------------------------------
# R36S 上のファイル配置
# ---------------------------------------------------------------------------
# HOME: llama-completion 本体やクラッシュログなど、本体側に置くファイルの基準ディレクトリ
# MODEL_DIR: .gguf モデル / SKK 辞書の配置ディレクトリ。
#   モデルはライセンス上リポジトリに同梱せず、SD カードや USB メモリなどの
#   外部ストレージに置く運用を想定しているため、--model-dir で上書きできる。
HOME = "/home/r36s"
LLAMA_CLI = os.path.join(HOME, "llama-completion")
LLAMA_DIR = HOME
MODEL_DIR = os.path.join(HOME, "models")


def _model_paths(model_dir):
    """MODEL_DIR を基準に、モデル / SKK 辞書のパス一式を作る."""
    chat_model = os.path.join(
        model_dir,
        "LFM2.5-1.2B-JP-202606-Q4_0.gguf",
    )
    skk_dict_paths = (
        os.path.join(model_dir, "SKK-JISYO.S"),
        "/usr/share/skk/SKK-JISYO.L",
        "/usr/share/skk/SKK-JISYO.S",
    )
    return chat_model, skk_dict_paths


CHAT_MODEL, SKK_DICT_PATHS = _model_paths(MODEL_DIR)

# RK3326 / 1GB 向け
# 旧 CTX_SIZE=64 は system プロンプト + 会話履歴を積むと
# それだけで context を使い切ってしまい、llama-completion が
# 生成トークン 0 個 (=標準出力が空) のまま終了する原因になっていた。
# 1.2B クラスの Q4_0 モデルなら ctx=512 でも
# KV キャッシュの増分はごく小さいため、1GB 機でも問題ない。
THREADS = 4
CTX_SIZE = 512
BATCH_SIZE = 4
CHAT_TOKENS = 48
TIMEOUT_SEC = 900

# プロンプト構築時、CTX_SIZE に対して
# system + user プロンプト + 生成トークン分が収まるように
# 確保しておく安全マージン (文字数 ≒ トークン数として概算)。
PROMPT_SAFETY_MARGIN = 16

SCREEN_W = 640
SCREEN_H = 480
FPS = 30

# フルスクリーン起動時はコンソールが見えないため、
# 致命的なクラッシュ時にここへ traceback を書き出す。
CRASH_LOG_PATH = os.path.join(HOME, "r36s_chat_crash.log")

REPEAT_DELAY_MS = 350
REPEAT_RATE_MS = 110

FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/ipafont-gothic/ipagp.ttf",
    "/usr/share/fonts/opentype/ipafont-gothic/ipag.ttf",
    "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf",
)

# R36S 実機で確認済み
JOY_ACTION_BY_BUTTON = {
    1: "A",
    0: "B",
    2: "X",
    3: "Y",
    4: "L1",
    5: "R1",
    6: "SELECT",
    7: "START",
}

# D-pad は axis / HAT ではなく JOYBUTTON
JOY_DPAD = {
    13: (0, -1),  # 上
    14: (0, 1),   # 下
    15: (-1, 0),  # 左
    16: (1, 0),   # 右
}

KEY_ACTION_BY_KEY = {
    pygame.K_RETURN: "A",
    pygame.K_z: "A",
    pygame.K_BACKSPACE: "B",
    pygame.K_x: "B",
    pygame.K_SPACE: "X",
    pygame.K_c: "X",
    pygame.K_v: "Y",
    pygame.K_q: "L1",
    pygame.K_w: "R1",
    pygame.K_TAB: "SELECT",
    pygame.K_ESCAPE: "START",
    pygame.K_F1: "START",
}

KEY_DPAD = {
    pygame.K_UP: (0, -1),
    pygame.K_DOWN: (0, 1),
    pygame.K_LEFT: (-1, 0),
    pygame.K_RIGHT: (1, 0),
}

LAYOUT_LETTERS = [
    list("qwertyuiop"),
    list("asdfghjkl-"),
    list("zxcvbnm,.?"),
]

LAYOUT_SYMBOLS = [
    list("1234567890"),
    list("!@#$%&*()_"),
    list("+=/:;'\"<>~"),
]


# ---------------------------------------------------------------------------
# ローマ字 → ひらがな
# ---------------------------------------------------------------------------
ROMAJI_TABLE = {
    "kya": "きゃ", "kyu": "きゅ", "kyo": "きょ",
    "gya": "ぎゃ", "gyu": "ぎゅ", "gyo": "ぎょ",
    "sha": "しゃ", "shu": "しゅ", "sho": "しょ",
    "sya": "しゃ", "syu": "しゅ", "syo": "しょ",
    "ja": "じゃ", "ju": "じゅ", "jo": "じょ",
    "jya": "じゃ", "jyu": "じゅ", "jyo": "じょ",
    "zya": "じゃ", "zyu": "じゅ", "zyo": "じょ",
    "cha": "ちゃ", "chu": "ちゅ", "cho": "ちょ",
    "tya": "ちゃ", "tyu": "ちゅ", "tyo": "ちょ",
    "nya": "にゃ", "nyu": "にゅ", "nyo": "にょ",
    "hya": "ひゃ", "hyu": "ひゅ", "hyo": "ひょ",
    "bya": "びゃ", "byu": "びゅ", "byo": "びょ",
    "pya": "ぴゃ", "pyu": "ぴゅ", "pyo": "ぴょ",
    "mya": "みゃ", "myu": "みゅ", "myo": "みょ",
    "rya": "りゃ", "ryu": "りゅ", "ryo": "りょ",
    "dya": "ぢゃ", "dyu": "ぢゅ", "dyo": "ぢょ",
    "fa": "ふぁ", "fi": "ふぃ", "fu": "ふ", "fe": "ふぇ", "fo": "ふぉ",
    "va": "ゔぁ", "vi": "ゔぃ", "vu": "ゔ", "ve": "ゔぇ", "vo": "ゔぉ",
    "shi": "し", "chi": "ち", "tsu": "つ",
    "si": "し", "ti": "ち", "tu": "つ", "hu": "ふ",
    "ji": "じ", "zi": "じ",
    "ka": "か", "ki": "き", "ku": "く", "ke": "け", "ko": "こ",
    "ga": "が", "gi": "ぎ", "gu": "ぐ", "ge": "げ", "go": "ご",
    "sa": "さ", "su": "す", "se": "せ", "so": "そ",
    "za": "ざ", "zu": "ず", "ze": "ぜ", "zo": "ぞ",
    "ta": "た", "te": "て", "to": "と",
    "da": "だ", "de": "で", "do": "ど",
    "na": "な", "ni": "に", "nu": "ぬ", "ne": "ね", "no": "の",
    "ha": "は", "hi": "ひ", "he": "へ", "ho": "ほ",
    "ba": "ば", "bi": "び", "bu": "ぶ", "be": "べ", "bo": "ぼ",
    "pa": "ぱ", "pi": "ぴ", "pu": "ぷ", "pe": "ぺ", "po": "ぽ",
    "ma": "ま", "mi": "み", "mu": "む", "me": "め", "mo": "も",
    "ya": "や", "yu": "ゆ", "yo": "よ",
    "ra": "ら", "ri": "り", "ru": "る", "re": "れ", "ro": "ろ",
    "wa": "わ", "wi": "うぃ", "we": "うぇ", "wo": "を",
    "xa": "ぁ", "xi": "ぃ", "xu": "ぅ", "xe": "ぇ", "xo": "ぉ",
    "la": "ぁ", "li": "ぃ", "lu": "ぅ", "le": "ぇ", "lo": "ぉ",
    "xya": "ゃ", "xyu": "ゅ", "xyo": "ょ", "xtu": "っ",
    "lya": "ゃ", "lyu": "ゅ", "lyo": "ょ", "ltu": "っ",
    "a": "あ", "i": "い", "u": "う", "e": "え", "o": "お",
}

ROMAJI_KEYS = tuple(sorted(ROMAJI_TABLE, key=len, reverse=True))
VOWELS = "aeiou"


def romaji_to_hiragana(text, final=False):
    buf = text.lower()
    output = []

    while buf:
        first = buf[0]

        if not ("a" <= first <= "z"):
            output.append(first)
            buf = buf[1:]
            continue

        if (
            len(buf) >= 2
            and buf[0] == buf[1]
            and buf[0] not in ("n", *VOWELS)
        ):
            output.append("っ")
            buf = buf[1:]
            continue

        key = next(
            (item for item in ROMAJI_KEYS if buf.startswith(item)),
            None,
        )

        if key:
            output.append(ROMAJI_TABLE[key])
            buf = buf[len(key):]
            continue

        if first == "n":
            if len(buf) == 1:
                if final:
                    output.append("ん")
                    buf = ""
                break

            following = buf[1]

            if following == "'":
                output.append("ん")
                buf = buf[2:]
                continue

            if following == "n":
                output.append("ん")
                buf = buf[1:]
                continue

            if following not in VOWELS + "yn":
                output.append("ん")
                buf = buf[1:]
                continue

        if not final and any(item.startswith(buf) for item in ROMAJI_KEYS):
            break

        output.append(first)
        buf = buf[1:]

    return "".join(output), buf


# ---------------------------------------------------------------------------
# SKK 辞書
# ---------------------------------------------------------------------------
class SKKDictionary:
    def __init__(self):
        self.entries = {}

    def load_first_available(self, paths):
        for path in paths:
            if not os.path.isfile(path):
                continue

            for encoding in ("utf-8", "euc_jp", "shift_jis"):
                try:
                    with open(path, "r", encoding=encoding) as handle:
                        self._load_lines(handle)

                    return path

                except UnicodeDecodeError:
                    self.entries.clear()

        return None

    def _load_lines(self, lines):
        for line in lines:
            if not line or line.startswith(";"):
                continue

            match = re.match(r"^(\S+)\s+/(.*)$", line.rstrip("\n"))

            if not match:
                continue

            key, body = match.groups()
            candidates = []

            for value in body.split("/"):
                value = value.split(";", 1)[0].strip()

                if value:
                    candidates.append(value)

            if candidates:
                self.entries[key] = candidates

    def lookup(self, reading):
        return list(
            self.entries.get(
                reading,
                self.entries.get(reading + "*", []),
            )
        )


# ---------------------------------------------------------------------------
# llama.cpp
# ---------------------------------------------------------------------------
def short_text(value, limit=190):
    value = str(value).replace("\r", " ").replace("\n", " ").strip()

    if len(value) <= limit:
        return value

    return value[: limit - 1] + "…"


def clean_output(raw):
    text = raw.strip()
    text = text.replace("[end of text]", "").strip()

    assistant = re.search(
        r"<\|im_start\|>\s*assistant\s*",
        text,
    )

    if assistant:
        text = text[assistant.end():]

    text = re.split(
        r"<\|im_end\|>|<\|endoftext\|>",
        text,
        maxsplit=1,
    )[0]

    text = re.sub(
        r"^assistant\s*[:：]?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    )

    return text.strip()


def _fit_prompt_to_context(system_prompt, user_prompt, max_tokens):
    """system/user プロンプトが CTX_SIZE をはみ出さないように調整する.

    トークナイザを持たないため 1 文字 ≒ 1 トークンとして、
    日本語を含む最悪ケースでも安全側に倒す近似で切り詰める。
    はみ出した分は古い方 (先頭) を捨て、直近の文脈 (末尾) を残す。
    """
    budget = (
        CTX_SIZE
        - max_tokens
        - len(system_prompt)
        - PROMPT_SAFETY_MARGIN
    )

    if budget < 8:
        # system プロンプト自体が大きすぎる場合の最終防衛ライン
        budget = 8

    if len(user_prompt) > budget:
        user_prompt = user_prompt[-budget:]

    return user_prompt


def run_llama_cli(
    model,
    system_prompt,
    user_prompt,
    max_tokens,
    log,
):
    if not os.path.isfile(LLAMA_CLI):
        raise RuntimeError(
            "llama-completion がありません: " + LLAMA_CLI
        )

    if not os.path.isfile(model):
        raise RuntimeError(
            "モデルがありません: " + model
        )

    fitted_prompt = _fit_prompt_to_context(
        system_prompt,
        user_prompt,
        max_tokens,
    )

    if len(fitted_prompt) != len(user_prompt):
        log(
            "プロンプトが CTX_SIZE({}) を超えるため切り詰め: "
            "{}文字 -> {}文字".format(
                CTX_SIZE,
                len(user_prompt),
                len(fitted_prompt),
            )
        )

    user_prompt = fitted_prompt

    cmd = [
        LLAMA_CLI,
        "-m", model,
        "-st",
        "-sys", system_prompt,
        "-p", user_prompt,
        "-n", str(max_tokens),
        "-c", str(CTX_SIZE),
        "-b", str(BATCH_SIZE),
        "-t", str(THREADS),
        "--temp", "0.1",
        "--top-p", "1.0",
        "--min-p", "0.1",
        "--repeat-penalty", "1.05",
        "--no-display-prompt",
    ]

    env = os.environ.copy()
    old_path = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = LLAMA_DIR + (
        ":" + old_path if old_path else ""
    )

    log(
        "LLAMA 起動: {}  n={} ctx={} batch={} t={}".format(
            os.path.basename(model),
            max_tokens,
            CTX_SIZE,
            BATCH_SIZE,
            THREADS,
        )
    )

    process = subprocess.Popen(
        cmd,
        cwd=LLAMA_DIR,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
        env=env,
    )

    stdout_parts = []
    stderr_parts = []

    def drain(stream, label, collected):
        try:
            for raw_line in iter(stream.readline, ""):
                collected.append(raw_line)
                line = raw_line.rstrip()

                if line:
                    log(
                        "{} | {}".format(
                            label,
                            short_text(line),
                        )
                    )
        finally:
            stream.close()

    out_thread = threading.Thread(
        target=drain,
        args=(process.stdout, "stdout", stdout_parts),
        daemon=True,
    )

    err_thread = threading.Thread(
        target=drain,
        args=(process.stderr, "stderr", stderr_parts),
        daemon=True,
    )

    out_thread.start()
    err_thread.start()

    deadline = time.monotonic() + TIMEOUT_SEC

    while process.poll() is None:
        if time.monotonic() > deadline:
            log("LLAMA タイムアウト。プロセスを停止します")
            process.terminate()

            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()

            raise RuntimeError(
                "LLM処理がタイムアウトしました"
            )

        time.sleep(0.05)

    out_thread.join(timeout=2)
    err_thread.join(timeout=2)

    stdout = "".join(stdout_parts)
    stderr = "".join(stderr_parts)

    log(
        "LLAMA 終了: returncode={}".format(
            process.returncode
        )
    )

    if process.returncode != 0:
        raise RuntimeError(
            "llama-completion failed: " +
            short_text(stderr or stdout or "詳細なし", 1000)
        )

    result = clean_output(stdout)

    if not result:
        raise RuntimeError(
            "llama-completion の出力が空です "
            "(ctx={} を使い切った可能性があります。"
            "stderr: {})".format(
                CTX_SIZE,
                short_text(stderr or "なし", 300),
            )
        )

    return result


def ask_chat_model(text, log):
    system = (
        "あなたは親切で正確な日本語アシスタントです。"
        "会話の文脈を踏まえ、最後の質問に日本語で簡潔に答えてください。"
        "分からないことは推測せず、分からないと答えてください。"
    )

    return run_llama_cli(
        CHAT_MODEL,
        system,
        text,
        CHAT_TOKENS,
        log,
    )

class App:
    def __init__(self, windowed=False, calibrate=False):
        pygame.init()
        pygame.joystick.init()

        flags = 0 if windowed else pygame.FULLSCREEN

        self.screen = pygame.display.set_mode(
            (SCREEN_W, SCREEN_H),
            flags,
        )

        pygame.display.set_caption("R36S JP-Bridge Chat")

        self.clock = pygame.time.Clock()
        self.calibrate = calibrate
        self.running = True

        self.quit_confirm = False
        self.font = self._load_font(18)
        self.font_small = self._load_font(13)
        self.font_tiny = self._load_font(12)
        self.font_big = self._load_font(22)

        self.ui_queue = queue.Queue()
        self._held = {}

        self.busy = False
        self.busy_msg = "待機中"

        self.chat_log = []

        self.layout = LAYOUT_LETTERS
        self.input_mode = "JP"
        self.cursor_x = 0
        self.cursor_y = 0

        self.romaji_buf = ""
        self.hira_buf = ""
        self.committed = ""

        self.henkan_mode = False
        self.candidates = []
        self.candidate_index = 0

        self.skk = SKKDictionary()
        dictionary = self.skk.load_first_available(
            SKK_DICT_PATHS
        )

        if dictionary:
            self.log(
                "SKK 辞書を読込: {} ({}語)".format(
                    dictionary,
                    len(self.skk.entries),
                )
            )
        else:
            self.log(
                "警告: SKK 辞書が見つかりません。"
                "ひらがな入力は使用できます"
            )

        self.joystick = None

        if pygame.joystick.get_count() > 0:
            self.joystick = pygame.joystick.Joystick(0)
            self.joystick.init()

            self.log(
                "Joystick: " + self.joystick.get_name()
            )
        else:
            self.log("警告: Joystick が見つかりません")

        self.log(
            "起動完了: D-pad はボタン 13/14/15/16 のみを使用"
        )
        self.log(
            "アナログスティックと HAT は"
            "カーソル移動に使用しません"
        )

    def _load_font(self, size):
        for path in FONT_CANDIDATES:
            if os.path.isfile(path):
                try:
                    return pygame.font.Font(path, size)
                except pygame.error:
                    pass

        match = pygame.font.match_font(
            "Noto Sans CJK JP"
        )

        if match:
            return pygame.font.Font(match, size)

        return pygame.font.Font(None, size)

    def log(self, message):
        line = "[{}] {}".format(
            time.strftime("%H:%M:%S"),
            str(message),
        )

        print(line, flush=True)

    def _drain_ui_queue(self):
        while True:
            try:
                kind, value = self.ui_queue.get_nowait()
            except queue.Empty:
                break

            if kind == "status":
                self.busy_msg = value

            elif kind == "assistant":
                self.chat_log.append(("ai", value))

            elif kind == "error":
                self.chat_log.append(("error", value))

            elif kind == "idle":
                self.busy = False
                self.busy_msg = "待機中"


    def _handle_action(self, action):
        # 終了確認中
        if self.quit_confirm:
            if action == "A":
                self.log("終了します")
                self.running = False

            elif action == "B":
                self.quit_confirm = False
                self.log("終了をキャンセル")

            return

        if action == "A":
            self._on_confirm()

        elif action == "B":
            # 文字がある場合は従来どおり削除・変換キャンセル
            if (
                self.henkan_mode
                or self.romaji_buf
                or self.hira_buf
                or self.committed
            ):
                self._on_back()

            # 文字が無い場合だけ終了確認
            else:
                self.quit_confirm = True
                self.log("終了確認: A=終了 / B=戻る")

        elif action == "X":
            self._input_char(" ")

        elif action == "Y":
            self._start_henkan()

        elif action == "L1":
            self._cycle_candidate(-1)

        elif action == "R1":
            self._cycle_candidate(1)

        elif action == "SELECT":
            self._flush_roman()

            if self.input_mode == "JP":
                self.input_mode = "EN"
                self.layout = LAYOUT_LETTERS

            elif self.input_mode == "EN":
                self.input_mode = "SYMBOL"
                self.layout = LAYOUT_SYMBOLS

            else:
                self.input_mode = "JP"
                self.layout = LAYOUT_LETTERS

            self.cursor_x = 0
            self.cursor_y = 0
            self.log("入力モード: " + self.input_mode)

        elif action == "START":
            self._send_message()

    def _press_direction(
        self,
        source,
        key,
        direction,
        now,
    ):
        token = (source, key)

        if token in self._held:
            return

        self._move_cursor(*direction)

        self._held[token] = (
            direction[0],
            direction[1],
            now + REPEAT_DELAY_MS,
        )

    def _release_direction(self, source, key):
        self._held.pop((source, key), None)

    def _repeat_held(self, now):
        for token, (dx, dy, next_repeat) in list(
            self._held.items()
        ):
            if now < next_repeat:
                continue

            self._move_cursor(dx, dy)

            while next_repeat <= now:
                next_repeat += REPEAT_RATE_MS

            self._held[token] = (
                dx,
                dy,
                next_repeat,
            )

    def _handle_events(self):
        now = pygame.time.get_ticks()

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.running = False

            elif event.type == pygame.JOYBUTTONDOWN:
                if self.calibrate:
                    self.log(
                        "calibrate JOYBUTTONDOWN: {}".format(
                            event.button
                        )
                    )

                if event.button in JOY_DPAD:
                    self._press_direction(
                        "joy_dpad",
                        event.button,
                        JOY_DPAD[event.button],
                        now,
                    )
                else:
                    action = JOY_ACTION_BY_BUTTON.get(
                        event.button
                    )

                    if action:
                        self._handle_action(action)

            elif event.type == pygame.JOYBUTTONUP:
                if self.calibrate:
                    self.log(
                        "calibrate JOYBUTTONUP: {}".format(
                            event.button
                        )
                    )

                if event.button in JOY_DPAD:
                    self._release_direction(
                        "joy_dpad",
                        event.button,
                    )

            # axis / HAT は診断表示だけで、カーソルには使わない
            elif event.type == pygame.JOYAXISMOTION:
                if self.calibrate:
                    self.log(
                        "calibrate AXIS {} = {:.3f} (ignored)".format(
                            event.axis,
                            event.value,
                        )
                    )

            elif event.type == pygame.JOYHATMOTION:
                if self.calibrate:
                    self.log(
                        "calibrate HAT {} = {} (ignored)".format(
                            event.hat,
                            event.value,
                        )
                    )

            elif event.type == pygame.KEYDOWN:
                if (
                    event.key == pygame.K_c
                    and pygame.key.get_mods() & pygame.KMOD_CTRL
                ):
                    self.running = False

                elif event.key in KEY_DPAD:
                    self._press_direction(
                        "key_dpad",
                        event.key,
                        KEY_DPAD[event.key],
                        now,
                    )

                elif event.key in KEY_ACTION_BY_KEY:
                    self._handle_action(
                        KEY_ACTION_BY_KEY[event.key]
                    )

            elif (
                event.type == pygame.KEYUP
                and event.key in KEY_DPAD
            ):
                self._release_direction(
                    "key_dpad",
                    event.key,
                )

        self._repeat_held(now)

    def _move_cursor(self, dx, dy):
        self.cursor_y = max(
            0,
            min(
                len(self.layout) - 1,
                self.cursor_y + dy,
            ),
        )

        self.cursor_x = max(
            0,
            min(
                len(self.layout[self.cursor_y]) - 1,
                self.cursor_x + dx,
            ),
        )

    def _flush_roman(self):
        if not self.romaji_buf:
            return

        converted, rest = romaji_to_hiragana(
            self.romaji_buf,
            final=True,
        )

        self.hira_buf += converted + rest
        self.romaji_buf = ""


    def _input_char(self, character):
        if self.henkan_mode:
            self._commit_candidate()

        # ENモードではローマ字変換をせず、そのまま英字入力
        if self.input_mode == "EN":
            self._flush_roman()
            self.hira_buf += character
            return

        if character.isalpha():
            self.romaji_buf += character

            converted, rest = romaji_to_hiragana(
                self.romaji_buf
            )

            self.hira_buf += converted
            self.romaji_buf = rest

        else:
            self._flush_roman()
            self.hira_buf += character

    def _on_confirm(self):
        if self.henkan_mode:
            self._commit_candidate()
            return

        self._input_char(
            self.layout[self.cursor_y][self.cursor_x]
        )

    def _on_back(self):
        if self.henkan_mode:
            self.henkan_mode = False
            self.candidates = []
            self.log("変換をキャンセル")

        elif self.romaji_buf:
            self.romaji_buf = self.romaji_buf[:-1]

        elif self.hira_buf:
            self.hira_buf = self.hira_buf[:-1]

        elif self.committed:
            self.committed = self.committed[:-1]


    def _start_henkan(self):
        if self.input_mode == "EN":
            self.log("ENモードでは漢字変換は使いません")
            return

        self._flush_roman()

        if not self.hira_buf:
            return

        self.candidates = self.skk.lookup(
            self.hira_buf
        )

        self.candidate_index = 0
        self.henkan_mode = True

        if self.candidates:
            self.log(
                "変換候補: {}件".format(
                    len(self.candidates)
                )
            )
        else:
            self.log(
                "変換候補なし: A でひらがなを確定できます"
            )

    def _cycle_candidate(self, direction):
        if self.henkan_mode and self.candidates:
            self.candidate_index = (
                self.candidate_index + direction
            ) % len(self.candidates)

    def _commit_candidate(self):
        if self.candidates:
            self.committed += self.candidates[
                self.candidate_index
            ]
        else:
            self.committed += self.hira_buf

        self.hira_buf = ""
        self.romaji_buf = ""
        self.candidates = []
        self.henkan_mode = False


    def _send_message(self):
        if self.busy:
            self.log("送信不可: LLM 処理中です")
            return

        if self.henkan_mode:
            self._commit_candidate()

        self._flush_roman()

        text = (self.committed + self.hira_buf).strip()

        if not text:
            self.log("送信する文字がありません")
            return

        self.committed = ""
        self.hira_buf = ""
        self.romaji_buf = ""

        self.chat_log.append(("user", text))

        # 今回の発言を含む、直近3往復分を保持
        history = list(self.chat_log[-6:])

        self.busy = True
        self.busy_msg = "生成準備中"

        self.log(
            "入力を送信: " + short_text(text, 120)
        )

        threading.Thread(
            target=self._run_pipeline,
            args=(history,),
            daemon=True,
        ).start()

    def _set_worker_status(self, message):
        self.ui_queue.put(("status", message))

    def _run_pipeline(self, history):
        try:
            lines = [
                "以下は直近の会話です。",
                "最後のユーザー発言に自然な日本語で答えてください。",
                "",
            ]

            for role, body in history[-6:]:
                if role == "user":
                    label = "ユーザー"
                elif role == "ai":
                    label = "アシスタント"
                else:
                    continue

                lines.append(
                    "{}: {}".format(
                        label,
                        str(body)[-160:],
                    )
                )

            prompt = "\n".join(lines)

            self._set_worker_status("生成中")

            self.log(
                "チャット開始: 履歴{}件".format(len(history))
            )

            answer = ask_chat_model(prompt, self.log)

            self.log(
                "チャット完了: " + short_text(answer, 160)
            )

            self.ui_queue.put(
                ("assistant", answer)
            )

        except Exception as exc:
            message = "{}: {}".format(
                type(exc).__name__,
                short_text(exc, 240),
            )

            self.log("ERROR: " + message)

            for line in traceback.format_exc().rstrip().splitlines()[-5:]:
                self.log(
                    "TRACE: " + short_text(line, 220)
                )

            self.ui_queue.put(("error", message))

        finally:
            self.ui_queue.put(("idle", None))

    def _fit_text(self, font, text, width):
        if font.size(text)[0] <= width:
            return text

        marker = "…"

        while text and font.size(text + marker)[0] > width:
            text = text[:-1]

        return text + marker

    def _wrap_text(self, font, text, width):
        lines = []
        current = ""

        for char in str(text):
            if char == "\n":
                lines.append(current)
                current = ""

            elif font.size(current + char)[0] <= width:
                current += char

            else:
                lines.append(current)
                current = char

        if current or not lines:
            lines.append(current)

        return lines

    def _text(
        self,
        text,
        font,
        color,
        x,
        y,
        width=None,
    ):
        if width is not None:
            text = self._fit_text(
                font,
                str(text),
                width,
            )

        self.screen.blit(
            font.render(str(text), True, color),
            (x, y),
        )

    def _panel(
        self,
        rect,
        border=(58, 74, 94),
        fill=(13, 20, 30),
    ):
        pygame.draw.rect(self.screen, fill, rect)
        pygame.draw.rect(self.screen, border, rect, 1)

    def _draw(self):
        self.screen.fill((8, 13, 20))

        state_color = (
            (255, 210, 90)
            if self.busy
            else (120, 225, 160)
        )

        self._text(
            "R36S JP-Bridge Chat",
            self.font_big,
            (220, 235, 250),
            10,
            4,
        )

        self._text(
            self.busy_msg,
            self.font_small,
            state_color,
            360,
            10,
            270,
        )

        self._panel((8, 34, 624, 135))

        visible_lines = []

        for role, text in self.chat_log[-5:]:
            if role == "user":
                prefix = "あなた: "
                color = (116, 184, 255)
            elif role == "ai":
                prefix = "AI: "
                color = (143, 232, 153)
            else:
                prefix = "ERROR: "
                color = (255, 120, 110)

            for line in self._wrap_text(
                self.font_small,
                prefix + text,
                606,
            ):
                visible_lines.append((line, color))

        for index, (line, color) in enumerate(
            visible_lines[-8:]
        ):
            self._text(
                line,
                self.font_small,
                color,
                15,
                39 + index * 17,
                610,
            )

        self._panel(
            (8, 174, 624, 37),
            border=(90, 133, 185),
            fill=(15, 26, 39),
        )

        input_text = (
            self.committed
            + self.hira_buf
            + self.romaji_buf
        )

        self._text(
            input_text + "▏",
            self.font,
            (238, 242, 246),
            15, 182, 607,
        )

        self._panel(
            (8, 215, 624, 27),
            border=(95, 83, 135),
            fill=(20, 17, 31),
        )

        if self.henkan_mode:
            if self.candidates:
                items = []

                for offset in range(
                    min(3, len(self.candidates))
                ):
                    index = (
                        self.candidate_index + offset
                    ) % len(self.candidates)

                    marker = ">" if offset == 0 else " "

                    items.append(
                        "{}{}".format(
                            marker,
                            self.candidates[index],
                        )
                    )

                candidate_text = (
                    "候補 " + "  ".join(items)
                )
            else:
                candidate_text = (
                    "候補なし  A: ひらがな確定 / B: 戻る"
                )

            self._text(
                candidate_text,
                self.font_small,
                (220, 188, 255),
                15, 221, 607,
            )

        else:
            self._text(
                "Y: 漢字変換    L1/R1: 候補切替    START: 送信",
                self.font_small,
                (150, 160, 180),
                15,
                178,
                607,
            )

        keyboard_y = 270
        cell_w = 62
        cell_h = 48

        for row, keys in enumerate(self.layout):
            for col, key in enumerate(keys):
                rect = pygame.Rect(
                    10 + col * cell_w,
                    keyboard_y + row * 52,
                    58,
                    cell_h,
                )

                selected = (
                    row == self.cursor_y
                    and col == self.cursor_x
                )

                pygame.draw.rect(
                    self.screen,
                    (56, 112, 180)
                    if selected
                    else (26, 43, 61),
                    rect,
                )

                pygame.draw.rect(
                    self.screen,
                    (190, 225, 255)
                    if selected
                    else (76, 101, 126),
                    rect,
                    1,
                )

                glyph = self.font.render(
                    key,
                    True,
                    (255, 255, 255),
                )

                self.screen.blit(
                    glyph,
                    glyph.get_rect(center=rect.center),
                )


        footer = (
            "A 入力  B 削除  X 空白  Y 変換  "
            "L/R 候補  SELECT JP/EN/記号  START 送信"
        )

        self._text(
            footer,
            self.font_tiny,
            (150, 165, 183),
            10,
            456,
            620,
        )


        if self.quit_confirm:
            overlay = pygame.Surface(
                (SCREEN_W, SCREEN_H),
                pygame.SRCALPHA,
            )

            overlay.fill((0, 0, 0, 180))
            self.screen.blit(overlay, (0, 0))

            box = pygame.Rect(95, 170, 450, 135)

            pygame.draw.rect(
                self.screen,
                (24, 34, 50),
                box,
            )

            pygame.draw.rect(
                self.screen,
                (150, 190, 235),
                box,
                2,
            )

            self._text(
                "終了しますか？",
                self.font_big,
                (245, 245, 250),
                220,
                195,
            )

            self._text(
                "A: 終了     B: 戻る",
                self.font,
                (180, 220, 255),
                205,
                246,
            )

        pygame.display.flip()

    def run(self):
        try:
            while self.running:
                try:
                    self._drain_ui_queue()
                    self._handle_events()
                    self._draw()

                except Exception as exc:
                    # 1 フレーム内の予期しない例外でアプリ全体が
                    # 落ちないようにする。ログに残して次フレームへ続行する。
                    self.log(
                        "ERROR(loop): {}: {}".format(
                            type(exc).__name__,
                            short_text(exc, 240),
                        )
                    )

                    for line in (
                        traceback.format_exc()
                        .rstrip()
                        .splitlines()[-5:]
                    ):
                        self.log("TRACE: " + short_text(line, 220))

                    self.busy = False
                    self.busy_msg = "待機中"

                self.clock.tick(FPS)

        finally:
            pygame.quit()


def main():
    global MODEL_DIR, CHAT_MODEL, SKK_DICT_PATHS

    parser = argparse.ArgumentParser(
        description="R36S ローカル LLM チャット"
    )

    parser.add_argument(
        "--windowed",
        action="store_true",
        help="デバッグ用に 640x480 のウィンドウで起動",
    )

    parser.add_argument(
        "--calibrate",
        action="store_true",
        help="入力イベントをログへ表示",
    )

    parser.add_argument(
        "--model-dir",
        default=MODEL_DIR,
        help=(
            "モデル(.gguf)と SKK 辞書を置いたディレクトリ "
            "(SD カードや USB メモリなど外部ストレージのマウント先を指定。"
            "デフォルト: {})".format(MODEL_DIR)
        ),
    )

    args = parser.parse_args()

    MODEL_DIR = args.model_dir
    CHAT_MODEL, SKK_DICT_PATHS = _model_paths(MODEL_DIR)

    try:
        App(
            windowed=args.windowed,
            calibrate=args.calibrate,
        ).run()

    except Exception:
        trace = traceback.format_exc()
        print(trace, flush=True)

        try:
            with open(CRASH_LOG_PATH, "a", encoding="utf-8") as handle:
                handle.write(
                    "[{}]\n{}\n".format(
                        time.strftime("%Y-%m-%d %H:%M:%S"),
                        trace,
                    )
                )
        except OSError:
            pass

        raise


if __name__ == "__main__":
    main()
