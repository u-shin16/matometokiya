from __future__ import annotations

import hashlib
import html as html_lib
import hmac
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

from google import genai
from google.genai import types as genai_types
from dotenv import load_dotenv
from flask import Flask, Response, abort, jsonify, make_response, render_template, request
from docx import Document
from openpyxl import load_workbook
from pypdf import PdfReader

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = BASE_DIR / "templates"
app = Flask(__name__)

# ── SEOページ関連の設定 ────────────────────────────────────────────────────────
# アプリ本体（/app）とは切り離した、検索エンジン向けの静的ページ群で使う定数・
# ページ一覧。sitemap.xml もこの一覧から自動生成する。

SITE_NAME = "まとめときや"
SITE_URL = "https://matome.webtool-labs.com"
FIREBASE_AUTH_DOMAIN = "memo-app-9dd98.firebaseapp.com"
OPERATOR_NAME = "RakuYade"
OPERATOR_PROFILE_URL = "https://profile.webtool-labs.com/"
OPERATOR_SITE_URL = "https://webtool-labs.com/"
CONTACT_FORM_URL = (
    "https://docs.google.com/forms/d/e/1FAIpQLSePfOxSZwYoGcL7csdt1RbLY4eQ9gdu6ePqcgZ96xTxZj8GXA/viewform?usp=publish-editor"
)

# 狙うキーワードごとの1ページ。テンプレートは templates/seo/keywords/ 配下。
KEYWORD_PAGES = [
    {
        "slug": "hierarchical-memo",
        "keyword": "階層メモ アプリ",
        "label": "階層メモアプリとは",
        "template": "seo/keywords/hierarchical-memo.html",
    },
    {
        "slug": "free-mindmap",
        "keyword": "マインドマップ 作成 無料",
        "label": "無料マインドマップ作成",
        "template": "seo/keywords/free-mindmap.html",
    },
    {
        "slug": "organize-ideas",
        "keyword": "メモ アイデア整理",
        "label": "アイデア整理のコツ",
        "template": "seo/keywords/organize-ideas.html",
    },
    {
        "slug": "ai-memo-generator",
        "keyword": "AI メモ 自動生成",
        "label": "AIでメモを自動生成",
        "template": "seo/keywords/ai-memo-generator.html",
    },
    {
        "slug": "collaborative-memo",
        "keyword": "共同編集 メモ帳",
        "label": "共同編集メモ帳",
        "template": "seo/keywords/collaborative-memo.html",
    },
    {
        "slug": "structured-notes",
        "keyword": "ノート 構造化",
        "label": "ノートを構造化する",
        "template": "seo/keywords/structured-notes.html",
    },
]
KEYWORD_PAGES_BY_SLUG = {page["slug"]: page for page in KEYWORD_PAGES}

# 悩み系キーワードで書くブログ記事。テンプレートは templates/seo/blog/ 配下。
BLOG_POSTS = [
    {
        "slug": "organize-scattered-ideas",
        "title": "アイデアが頭の中でごちゃごちゃになる人へ。階層メモで思考を整理するコツ",
        "template": "seo/blog/organize-scattered-ideas.html",
    },
    {
        "slug": "mindmap-vs-memo",
        "title": "マインドマップとメモ、結局どっちを使えばいい？使い分けの考え方",
        "template": "seo/blog/mindmap-vs-memo.html",
    },
    {
        "slug": "ai-brainstorming-tips",
        "title": "一人ブレストで手が止まったときの、AIとメモアプリの組み合わせ方",
        "template": "seo/blog/ai-brainstorming-tips.html",
    },
]
BLOG_POSTS_BY_SLUG = {post["slug"]: post for post in BLOG_POSTS}

# /faq とランディングページ抜粋、FAQPage構造化データで共用する質問一覧。
FAQ_ITEMS = [
    {
        "question": "無料で使えますか？",
        "answer": "はい、無料プランで使い始められます。無料プランでは、メモは100件、マインドマップは1枚まで作れ、AIは1日3回（AIでメモやマップを作るのは1日1回）使えます。有料プラン（月300円）にすると、メモとマインドマップが無制限になり、メモとマップの同期・共同編集を始めること・画像の添付・履歴の全期間・自分のテンプレート保存・Claude連携・紙の色の変更が使えます。",
    },
    {
        "question": "会員登録は必要ですか？",
        "answer": "まとめときやを使うにはアカウント登録（メールアドレスまたはGoogleアカウント）が必要です。登録すればログインしたどの端末からでも続きから編集できます。",
    },
    {
        "question": "作成したメモはどこに保存されますか？",
        "answer": "メモはお使いのアカウントに紐づけてクラウド上に保存されます。端末を変えても、ログインすれば同じ内容を確認・編集できます。",
    },
    {
        "question": "他の人と一緒に編集できますか？",
        "answer": "はい。「共同編集」機能を使うと、合言葉を伝えるだけで複数人が同じメモをリアルタイムで編集できます。共同編集を始める（ホストになる）には有料プランが必要です。招かれて参加するのは無料プランでもできます。",
    },
    {
        "question": "AIでメモを作るとき、入力した内容は保存されますか？",
        "answer": "AI生成のために入力したテーマや添付ファイルは、生成処理のためだけに利用され、アップロード内容自体をサーバー側に保存することはありません。",
    },
    {
        "question": "AIアシスタント（Claude）と連携できますか？",
        "answer": "はい（有料プランの機能です）。アカウント画面の「Claude連携」で登録コマンドを発行し、ターミナルで1回実行すると、Claude Codeからメモやtodoの確認・作成・整理を頼めるようになります。鍵付きメモの内容は設定でオンにしない限り渡りません。メモの削除もゴミ箱への移動なので、いつでも元に戻せます。",
    },
    {
        "question": "作成したメモを他の形式で書き出せますか？",
        "answer": "メモはPDF・テキスト・Markdown形式で、マインドマップはPNG・SVG・PDF形式でダウンロードできます。",
    },
]


def get_public_pages() -> list[dict]:
    """sitemap.xml生成用の公開ページ一覧（パス・優先度・対応テンプレート）。
    アプリ内API・ログイン後にしか意味を持たないページは含めない。"""
    pages = [
        {"path": "/", "template": "seo/landing.html", "priority": "1.0"},
        {"path": "/app", "template": "index.html", "priority": "0.9"},
        {"path": "/how-to-use", "template": "seo/how_to_use.html", "priority": "0.6"},
        {"path": "/faq", "template": "seo/faq.html", "priority": "0.6"},
        {"path": "/about", "template": "seo/about.html", "priority": "0.4"},
        {"path": "/privacy", "template": "seo/privacy.html", "priority": "0.3"},
        {"path": "/terms", "template": "seo/terms.html", "priority": "0.3"},
        {"path": "/tokushoho", "template": "seo/tokushoho.html", "priority": "0.3"},
        {"path": "/contact", "template": "seo/contact.html", "priority": "0.4"},
    ]
    for page in KEYWORD_PAGES:
        pages.append({"path": f"/{page['slug']}", "template": page["template"], "priority": "0.8"})
    for post in BLOG_POSTS:
        pages.append({"path": f"/blog/{post['slug']}", "template": post["template"], "priority": "0.6"})
    return pages


@app.context_processor
def inject_seo_globals():
    def static_version(filename: str) -> int:
        try:
            return int((BASE_DIR / "static" / filename).stat().st_mtime)
        except OSError:
            return 0

    return {
        "site_name": SITE_NAME,
        "site_url": SITE_URL,
        "operator_name": OPERATOR_NAME,
        "operator_profile_url": OPERATOR_PROFILE_URL,
        "operator_site_url": OPERATOR_SITE_URL,
        "contact_form_url": CONTACT_FORM_URL,
        "keyword_pages": KEYWORD_PAGES,
        "blog_posts": BLOG_POSTS,
        "canonical_url": f"{SITE_URL}{request.path}",
        "current_year": datetime.now(tz=timezone.utc).year,
        "static_version": static_version,
    }

_USE_VERTEX_AI = os.getenv("USE_VERTEX_AI", "false").lower() == "true"
_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite")
_AI_FILE_MAX_BYTES = 10 * 1024 * 1024
_AI_FILE_TEXT_MAX_CHARS = 100_000
_AI_OFFICE_MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
_AI_DOCUMENT_EXTENSIONS = {".txt", ".md", ".csv", ".json", ".pdf", ".docx", ".xlsx"}
_AI_IMAGE_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".heif": "image/heif",
}
_AI_FILE_EXTENSIONS = _AI_DOCUMENT_EXTENSIONS | set(_AI_IMAGE_MIME_TYPES)
_TODO_API_TOKEN_HASH_ENV = "MATOME_TODO_API_TOKEN_SHA256"
_TODO_API_WRITE_TOKEN_HASH_ENV = "MATOME_TODO_API_WRITE_TOKEN_SHA256"
_TODO_API_UID_ENV = "MATOME_TODO_API_UID"
_CLAUDE_PAIRING_CODE_LENGTH = 8
_CLAUDE_PAIRING_CODE_TTL = timedelta(minutes=10)
_firestore_client = None

app.config["MAX_CONTENT_LENGTH"] = _AI_FILE_MAX_BYTES + (512 * 1024)

_NOTE_PROMPT = """\
あなたは階層型メモ生成AIです。与えられたテーマをもとに、階層構造のメモをJSON形式で生成してください。

出力はJSONオブジェクトのみ（マークダウンコードブロックや説明文は不要）:
{{
  "title": "ルートメモのタイトル",
  "content": "ルートメモの内容（概要や導入文）",
  "children": [
    {{
      "title": "セクション見出し",
      "content": "このセクションの詳細な内容",
      "children": [
        {{
          "title": "サブ項目",
          "content": "サブ項目の内容",
          "children": []
        }}
      ]
    }}
  ]
}}

ルール:
- 入力と同じ言語で出力する
- ルート: テーマ全体のタイトルと概要
- セクション: 3〜5個のメインセクション
- 各セクション: 具体的な説明文を content に記載
- サブ項目: 必要に応じて1〜3個
- content は文章で書く（箇条書き不可）
- 出力: JSONオブジェクトのみ

テーマ：{prompt}"""

_MINDMAP_PROMPT = """\
あなたはマインドマップ生成AIです。与えられたテーマや内容をもとに、マインドマップをJSON形式で生成してください。

出力はJSONオブジェクトのみ（マークダウンコードブロックや説明文は不要）:
{{
  "title": "ルートノードのタイトル",
  "memo": "テーマ全体の要約、背景、重要な観点を1〜3文で説明する",
  "children": [
    {{
      "title": "ブランチ",
      "memo": "このブランチで扱う内容、なぜ重要か、具体的に考えるポイントを1〜3文で説明する",
      "children": [
        {{
          "title": "サブ項目",
          "memo": "このサブ項目の具体的な内容、例、実行のヒントを1〜2文で説明する",
          "children": []
        }}
      ]
    }}
  ]
}}

ルール:
- 入力と同じ言語で出力する（日本語入力→日本語ノード）
- すべてのノードで memo を必ず生成する（空文字は禁止）
- memo はノード本文として読める自然な文章にする
- 詳細説明・背景・具体例・注意点・次のアクションは title ではなく memo に書く
- ルートタイトル：簡潔に（15文字以内推奨）
- メインブランチ：3〜6個
- 各ブランチのサブ項目：1〜4個
- 最大深さ：ルート＋2レベル
- ノードタイトル：短く明確に（20文字以内推奨）
- 出力：JSONオブジェクトのみ

テーマ・内容：{prompt}"""


def create_gemini_client():
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if _USE_VERTEX_AI:
        credentials_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
        if credentials_path and not Path(credentials_path).expanduser().is_file():
            if api_key:
                return genai.Client(api_key=api_key)
            raise RuntimeError(
                "Vertex AIの認証ファイルが見つかりません。"
                "GEMINI_API_KEYを設定するか、GOOGLE_APPLICATION_CREDENTIALSのパスを確認してください。"
            )
        project = os.getenv("GOOGLE_CLOUD_PROJECT", "")
        location = os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1")
        if not project:
            if api_key:
                return genai.Client(api_key=api_key)
            raise RuntimeError("GOOGLE_CLOUD_PROJECT が設定されていません")
        return genai.Client(vertexai=True, project=project, location=location)

    if not api_key:
        raise RuntimeError("GEMINI_API_KEY が設定されていません")
    return genai.Client(api_key=api_key)


def _decode_text_file(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp932"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("ファイルの文字コードを読み取れませんでした。UTF-8形式で保存してください。")


def _validate_office_archive(data: bytes) -> None:
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            total_size = sum(info.file_size for info in archive.infolist())
    except zipfile.BadZipFile as exc:
        raise ValueError("Officeファイルが破損しているか、形式が正しくありません。") from exc
    if total_size > _AI_OFFICE_MAX_UNCOMPRESSED_BYTES:
        raise ValueError("展開後のファイルサイズが大きすぎます。")


def _extract_pdf_text(data: bytes) -> str:
    reader = PdfReader(BytesIO(data))
    if reader.is_encrypted:
        try:
            unlocked = reader.decrypt("")
        except Exception as exc:
            raise ValueError("パスワード付きPDFは読み込めません。") from exc
        if not unlocked:
            raise ValueError("パスワード付きPDFは読み込めません。")
    return "\n\n".join(page.extract_text() or "" for page in reader.pages)


def _extract_docx_text(data: bytes) -> str:
    _validate_office_archive(data)
    document = Document(BytesIO(data))
    chunks = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            values = [cell.text.strip() for cell in row.cells]
            if any(values):
                chunks.append("\t".join(values))
    return "\n".join(chunks)


def _extract_xlsx_text(data: bytes) -> str:
    _validate_office_archive(data)
    workbook = load_workbook(BytesIO(data), read_only=True, data_only=False)
    chunks = []
    try:
        for sheet in workbook.worksheets:
            chunks.append(f"[シート: {sheet.title}]")
            for row in sheet.iter_rows(values_only=True):
                values = ["" if value is None else str(value) for value in row]
                if any(value.strip() for value in values):
                    chunks.append("\t".join(values))
    finally:
        workbook.close()
    return "\n".join(chunks)


def _get_validated_image_mime_type(filename: str, data: bytes) -> str:
    extension = Path(filename).suffix.lower()
    mime_type = _AI_IMAGE_MIME_TYPES.get(extension)
    if not mime_type:
        raise ValueError("対応していない画像形式です。")
    if not data:
        raise ValueError("ファイルが空です。")
    if len(data) > _AI_FILE_MAX_BYTES:
        raise ValueError("ファイルサイズは10MB以下にしてください。")

    is_valid = False
    if extension == ".png":
        is_valid = data.startswith(b"\x89PNG\r\n\x1a\n")
    elif extension in {".jpg", ".jpeg"}:
        is_valid = data.startswith(b"\xff\xd8\xff")
    elif extension == ".webp":
        is_valid = len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    else:
        heif_brands = {b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1"}
        is_valid = (
            len(data) >= 12
            and data[4:8] == b"ftyp"
            and data[8:12] in heif_brands
        )

    if not is_valid:
        raise ValueError("画像ファイルが破損しているか、形式が拡張子と一致しません。")
    return mime_type


def extract_ai_file_text(filename: str, data: bytes) -> str:
    extension = Path(filename).suffix.lower()
    if extension not in _AI_DOCUMENT_EXTENSIONS:
        supported = ", ".join(sorted(_AI_FILE_EXTENSIONS))
        raise ValueError(f"対応していないファイル形式です。対応形式: {supported}")
    if not data:
        raise ValueError("ファイルが空です。")
    if len(data) > _AI_FILE_MAX_BYTES:
        raise ValueError("ファイルサイズは10MB以下にしてください。")

    try:
        if extension in {".txt", ".md", ".csv"}:
            text = _decode_text_file(data)
        elif extension == ".json":
            parsed = json.loads(_decode_text_file(data))
            text = json.dumps(parsed, ensure_ascii=False, indent=2)
        elif extension == ".pdf":
            text = _extract_pdf_text(data)
        elif extension == ".docx":
            text = _extract_docx_text(data)
        else:
            text = _extract_xlsx_text(data)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("ファイルの内容を読み取れませんでした。") from exc

    text = text.replace("\x00", "").strip()
    if not text:
        raise ValueError("ファイルから文字を抽出できませんでした。画像のみのPDFには対応していません。")
    if len(text) > _AI_FILE_TEXT_MAX_CHARS:
        text = text[:_AI_FILE_TEXT_MAX_CHARS] + "\n\n[以降は文字数上限のため省略されました]"
    return text


def get_ai_input_from_request() -> tuple[str, genai_types.Part | None]:
    if request.is_json:
        data = _json_object()
        prompt = str(data.get("prompt", "")).strip()
        upload = None
    else:
        prompt = str(request.form.get("prompt", "")).strip()
        upload = request.files.get("file")

    file_text = ""
    filename = ""
    image_part = None
    if upload and upload.filename:
        filename = upload.filename.replace("\\", "/").rsplit("/", 1)[-1][:255]
        file_data = upload.read(_AI_FILE_MAX_BYTES + 1)
        extension = Path(filename).suffix.lower()
        if extension in _AI_IMAGE_MIME_TYPES:
            mime_type = _get_validated_image_mime_type(filename, file_data)
            image_part = genai_types.Part.from_bytes(data=file_data, mime_type=mime_type)
        else:
            file_text = extract_ai_file_text(filename, file_data)

    if not prompt and not file_text and image_part is None:
        raise ValueError("テーマを入力するか、ファイルを選択してください。")
    if image_part is not None:
        instruction = prompt or "添付画像の内容を読み取り、重要な情報を整理してください。"
        return f"依頼・テーマ:\n{instruction}\n\n添付画像: {filename}", image_part
    if not file_text:
        return prompt, None

    instruction = prompt or "添付ファイルの内容を整理してください。"
    return (
        f"依頼・テーマ:\n{instruction}\n\n"
        f"添付ファイル「{filename}」の内容:\n"
        "--- ファイル内容ここから ---\n"
        f"{file_text}\n"
        "--- ファイル内容ここまで ---"
    ), None


def build_ai_contents(prompt_template: str, prompt: str, image_part: genai_types.Part | None):
    formatted_prompt = prompt_template.format(prompt=prompt)
    if image_part is None:
        return formatted_prompt
    return [image_part, formatted_prompt]


def _extract_mindmap_memo(node: dict, title: str, depth: int) -> str:
    for key in ("memo", "content", "description", "summary", "detail", "details"):
        value = node.get(key)
        if isinstance(value, list):
            text = "\n".join(str(item).strip() for item in value if str(item).strip())
        else:
            text = str(value or "").strip()
        if text:
            return text

    if depth == 0:
        return f"{title}の全体像、主要な観点、深掘りすべきポイントを整理します。"
    return f"{title}について、目的・要点・具体例を整理するためのメモです。"


def normalize_ai_mindmap_tree(tree):
    if not isinstance(tree, dict):
        raise ValueError("AIの出力形式が正しくありません。")

    def normalize_node(node, depth=0):
        if not isinstance(node, dict):
            return None
        title = str(node.get("title") or "トピック").strip()[:80] or "トピック"
        children = node.get("children")
        if not isinstance(children, list):
            children = []
        return {
            "title": title,
            "memo": _extract_mindmap_memo(node, title, depth),
            "children": [
                child
                for child in (normalize_node(child_node, depth + 1) for child_node in children)
                if child
            ],
        }

    return normalize_node(tree)


def _get_bearer_token() -> str | None:
    authorization = request.headers.get("Authorization", "")
    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer":
        return None
    token = token.strip()
    return token or None


_API_TOKEN_TYPE_READ = "read"
_API_TOKEN_TYPE_WRITE = "write"

# 1人が同時に持てる連携の数。端末を替えるたびに増えるので数個は必要だが、
# 無制限にすると使われていない鍵が残り続けるため上限を設ける。
_MAX_CLAUDE_CONNECTIONS = 5

# 連携が切れているときに、Claude Code側へ返す案内文。
# 「トークンが違う」だけだと利用者が次に何をすればいいか分からないため、
# 復旧手順そのものをエラーメッセージに含める。
_CLAUDE_RECONNECT_HINT = (
    "まとめときやとの連携が切れています。"
    "まとめときやを開き、アカウント画面の「Claude連携」から「Claude Codeと連携する」を押して、"
    "表示されたコマンドをターミナルで実行し直してください。"
    "「already exists」と出た場合は、先に `claude mcp remove matometokiya -s user` を実行してください。"
)


def _lookup_user_token_uid(token_hash: str, token_type: str) -> str | None:
    """一般ユーザー用トークンのハッシュから、対応するuidをFirestoreの api_tokens コレクションで引く。"""
    doc = get_firestore_client().collection("api_tokens").document(token_hash).get()
    if not doc.exists:
        return None
    data = doc.to_dict() or {}
    if data.get("type") != token_type:
        return None
    uid = data.get("uid")
    return str(uid) if uid else None


def _is_valid_admin_token(token_hash_env: str, presented_hash: str) -> str | None:
    """管理者用の固定トークン（環境変数）と一致すればuidを返す。"""
    expected_hash = os.getenv(token_hash_env, "").strip().lower()
    admin_uid = os.getenv(_TODO_API_UID_ENV, "").strip()
    if (
        len(expected_hash) != 64
        or any(character not in "0123456789abcdef" for character in expected_hash)
        or not admin_uid
    ):
        return None
    if not hmac.compare_digest(presented_hash, expected_hash):
        return None
    return admin_uid


def _authenticate_todo_api_request(token_hash_env: str, token_type: str):
    token = _get_bearer_token()
    if token is None:
        return None, (
            jsonify(error="Bearerトークンが必要です。"),
            401,
            {
                "Cache-Control": "no-store",
                "WWW-Authenticate": 'Bearer realm="matometokiya-todos"',
            },
        )

    presented_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    admin_uid = _is_valid_admin_token(token_hash_env, presented_hash)
    if admin_uid:
        return admin_uid, None

    try:
        user_uid = _lookup_user_token_uid(presented_hash, token_type)
    except Exception as error:
        app.logger.exception("Todo APIのトークン確認に失敗しました。")
        return None, _token_check_failed_response(error)

    if user_uid:
        # /mcp と同じく、有料プランの確認をする（REST APIを直接呼んで抜けられないように）。
        # 課金の設定が無いうちは claude_connect_allowed は常に True なので、今までと変わらない。
        try:
            allowed = claude_connect_allowed(user_uid)
        except Exception as error:
            app.logger.exception("Todo APIのプラン確認に失敗しました。")
            return None, _token_check_failed_response(error)
        if not allowed:
            return None, (jsonify(error=CLAUDE_PLAN_REQUIRED_MESSAGE), 402, {"Cache-Control": "no-store"})
        return user_uid, None

    return None, (
        jsonify(error=_CLAUDE_RECONNECT_HINT),
        401,
        {
            "Cache-Control": "no-store",
            "WWW-Authenticate": 'Bearer realm="matometokiya-todos"',
        },
    )


def authenticate_todo_api_request():
    return _authenticate_todo_api_request(_TODO_API_TOKEN_HASH_ENV, _API_TOKEN_TYPE_READ)


def authenticate_todo_write_api_request():
    """完了マーク用の書き込みAPI認証。読み取り用とは別のトークンを要求する。"""
    return _authenticate_todo_api_request(_TODO_API_WRITE_TOKEN_HASH_ENV, _API_TOKEN_TYPE_WRITE)


def _ensure_firebase_app():
    """firebase_adminのデフォルトAppを、正しいプロジェクトIDで初期化しておく。"""
    import firebase_admin
    from firebase_admin import credentials

    # GOOGLE_CLOUD_PROJECT はVertex AI用に別プロジェクトを指す場合があるため、
    # Firestoreの接続先プロジェクトはFIREBASE_AUTH_DOMAINから明示的に固定する。
    firebase_project_id = FIREBASE_AUTH_DOMAIN.split(".")[0]
    options = {"projectId": firebase_project_id}

    try:
        firebase_admin.get_app()
    except ValueError:
        service_account_json = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON", "").strip()
        if service_account_json:
            credential = credentials.Certificate(json.loads(service_account_json))
            firebase_admin.initialize_app(credential, options)
        else:
            firebase_admin.initialize_app(options=options)


def get_firestore_client():
    global _firestore_client
    if _firestore_client is not None:
        return _firestore_client

    from firebase_admin import firestore

    _ensure_firebase_app()
    _firestore_client = firestore.client()
    return _firestore_client


def _json_object() -> dict:
    """リクエスト本文のJSONを辞書として返す。辞書でなければ（[1] や "x" など）空の辞書。
    `request.get_json() or {}` のままだと、配列が送られたとき .get() で500になるため。"""
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


def verify_firebase_id_token():
    """AuthorizationヘッダーのFirebase IDトークン（ログイン中の一般ユーザー用）を検証し、uidを返す。"""
    token = _get_bearer_token()
    if token is None:
        return None, (
            jsonify(error="ログイン情報が必要です。"),
            401,
            {"Cache-Control": "no-store"},
        )

    from firebase_admin import auth as firebase_auth

    _ensure_firebase_app()

    try:
        decoded = firebase_auth.verify_id_token(token)
    except Exception:
        return None, (
            jsonify(error="ログイン情報の確認に失敗しました。再度ログインし直してください。"),
            401,
            {"Cache-Control": "no-store"},
        )

    uid = decoded.get("uid")
    if not uid:
        return None, (
            jsonify(error="ログイン情報の確認に失敗しました。再度ログインし直してください。"),
            401,
            {"Cache-Control": "no-store"},
        )
    return uid, None


def _serialize_firestore_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _project_name_for_note(note_id: str, notes_by_id: dict[str, dict]) -> str | None:
    current_id = note_id
    seen: set[str] = set()
    while current_id:
        if current_id in seen:
            return None
        seen.add(current_id)
        current_note = notes_by_id.get(current_id)
        if current_note is None:
            return None
        parent_id = current_note.get("parent_id")
        if parent_id is None:
            title = str(current_note.get("title") or "").strip()
            return title or None
        current_id = str(parent_id)
    return None


def _ancestor_titles(note_id: str, notes_by_id: dict[str, dict]) -> list[str]:
    """指定メモの祖先のタイトルを、ルート側から順に並べて返す（メモ自身は含まない）。
    例：制作 > RakuYade > homepage のように、どのアプリの話かを辿れるようにする。"""
    titles = []
    current_id = note_id
    seen: set[str] = set()
    while True:
        if current_id in seen:
            break
        seen.add(current_id)
        current_note = notes_by_id.get(current_id)
        if current_note is None:
            break
        parent_id = current_note.get("parent_id")
        if parent_id is None:
            break
        parent_id = str(parent_id)
        parent_note = notes_by_id.get(parent_id)
        if parent_note is None:
            break
        title = str(parent_note.get("title") or "").strip()
        if title:
            titles.append(title)
        current_id = parent_id

    titles.reverse()
    return titles


def _child_notes(note_id: str, notes_by_id: dict[str, dict], include_locked: bool = False) -> list[dict]:
    """指定メモの直下の子メモを、order順に並べて返す。
    鍵付きの子メモは、include_locked=Trueのときだけ本文を含める（list_notesと同じ扱い）。"""
    children = []
    for child_id, child in notes_by_id.items():
        if str(child.get("parent_id") or "") != note_id:
            continue
        order = child.get("order")
        order = order if isinstance(order, (int, float)) else 0
        title = str(child.get("title") or "").strip()
        content = str(child.get("content") or "").strip()
        if child.get("locked") and not include_locked:
            content = ""
        if not title and not content:
            continue
        children.append({"order": order, "id": child_id, "title": title, "content": content})

    children.sort(key=lambda item: (item["order"], item["id"]))
    return [{"title": item["title"], "content": item["content"]} for item in children]


def build_incomplete_todo_payload(
    todo_documents: list[tuple[str, dict]],
    note_documents: list[tuple[str, dict]],
    project: str | None = None,
    include_locked: bool = False,
) -> list[dict]:
    """未完了のTodoを並べる。鍵付きメモの本文は、include_locked=True（利用者が
    「Claude連携」で許可している）のときだけ含める。"""
    notes_by_id = {document_id: data for document_id, data in note_documents}
    requested_project = project.strip() if project else None
    todos = []

    for document_id, data in todo_documents:
        if data.get("done") is not False:
            continue
        note_id = str(data.get("note_id") or "")
        note = notes_by_id.get(note_id)
        project_name = _project_name_for_note(note_id, notes_by_id) if note_id else None
        if requested_project is not None and project_name != requested_project:
            continue
        content = str((note or {}).get("title") or data.get("title") or "無題").strip()
        note_content = str((note or {}).get("content") or "").strip()
        if (note or {}).get("locked") and not include_locked:
            note_content = ""
        children = _child_notes(note_id, notes_by_id, include_locked) if note_id else []
        path = _ancestor_titles(note_id, notes_by_id) if note_id else []
        todos.append(
            {
                "id": document_id,
                "content": content or "無題",
                "note_content": note_content,
                "children": children,
                "path": path,
                "priority": None,
                "project": project_name,
                "created_at": _serialize_firestore_value(data.get("created_at")),
            }
        )

    return sorted(
        todos,
        key=lambda todo: (todo["created_at"], todo["id"]),
        reverse=True,
    )


# 全メモを読む処理は、メモの数だけFirestoreの読み取り回数を使う。無料プランは1日5万回で、
# 2026-12-14にこれを使い切って止まった。Claude連携は一覧・Todo・作成を続けて呼ぶので、
# 同じ人の全メモは短い間だけ使い回す。サーバー側で書き込んだら、その人の分を捨てる。
# アプリ画面からの書き込みはここを通らないので、最大でこの秒数だけ古い結果になることがある。
_USER_NOTES_CACHE_SECONDS = 60
_user_notes_cache: dict[str, tuple[float, list[tuple[str, dict]]]] = {}
_user_notes_cache_lock = threading.Lock()


FIRESTORE_QUOTA_MESSAGE = "今日のデータの読み込み上限に達しました。日本時間の17時ごろに元に戻ります。"


def _is_firestore_quota_error(error: BaseException) -> bool:
    """Firestoreの無料プランの1日の上限（429 Quota exceeded）に当たったか。"""
    try:
        from google.api_core.exceptions import ResourceExhausted
    except Exception:  # pragma: no cover
        return False
    return isinstance(error, ResourceExhausted)


def _token_check_failed_response(error: BaseException):
    """トークン確認でFirestoreを読めなかったときの返事。上限なら、そうと分かる言葉で返す。"""
    if _is_firestore_quota_error(error):
        return jsonify(error=FIRESTORE_QUOTA_MESSAGE), 503, {"Cache-Control": "no-store", "Retry-After": "3600"}
    return jsonify(error="トークンの確認に失敗しました。"), 502, {"Cache-Control": "no-store"}


def _log_firestore_reads(kind: str, count: int) -> None:
    """Firestoreから読んだメモの件数を記録に残す（1件＝読み取り1回）。
    1日にどこで何回使ったかを `journalctl -u memo | grep FIRESTORE_READS` で数えられるようにする。"""
    # app.loggerの既定はWARNING以上しか出ないので、標準エラーへ直接書く（journalに残る）
    print(f"FIRESTORE_READS kind={kind} count={count}", file=sys.stderr, flush=True)


def _user_note_documents(uid: str) -> list[tuple[str, dict]]:
    """この人の全メモ（ゴミ箱の中も含む）を (ID, 中身) の組で返す。60秒は前の結果を使い回す。"""
    now = time.monotonic()
    with _user_notes_cache_lock:
        cached = _user_notes_cache.get(uid)
    if cached is not None and now - cached[0] < _USER_NOTES_CACHE_SECONDS:
        documents = cached[1]
    else:
        notes_ref = get_firestore_client().collection("users").document(uid).collection("notes")
        documents = [(doc.id, doc.to_dict() or {}) for doc in notes_ref.stream()]
        _log_firestore_reads("all_notes", len(documents))
        with _user_notes_cache_lock:
            _user_notes_cache[uid] = (now, documents)
    # 呼び出し側が中身を書き換えても、使い回す元が変わらないように写しを渡す
    return [(doc_id, dict(data)) for doc_id, data in documents]


def _forget_user_notes_cache(uid: str) -> None:
    with _user_notes_cache_lock:
        _user_notes_cache.pop(uid, None)


def _cached_user_note_documents(uid: str) -> list[tuple[str, dict]] | None:
    """使い回せる全メモがあれば返す。無ければNone（Firestoreは読まない）。"""
    with _user_notes_cache_lock:
        cached = _user_notes_cache.get(uid)
    if cached is None or time.monotonic() - cached[0] >= _USER_NOTES_CACHE_SECONDS:
        return None
    return [(doc_id, dict(data)) for doc_id, data in cached[1]]


def _todo_note_documents(uid: str, note_ids: list[str]) -> list[tuple[str, dict]]:
    """Todoに付いたメモと、その祖先・直下の子メモだけを読む（全メモは読まない）。"""
    from google.cloud.firestore_v1.base_query import FieldFilter

    notes_ref = get_firestore_client().collection("users").document(uid).collection("notes")
    found: dict[str, dict] = {}

    def load(note_id: str) -> dict | None:
        if note_id in found:
            return found[note_id]
        snapshot = notes_ref.document(note_id).get()
        data = (snapshot.to_dict() or {}) if snapshot.exists else None
        if data is not None:
            found[note_id] = data
        return data

    for note_id in note_ids:
        current_id = note_id
        seen: set[str] = set()
        while current_id and current_id not in seen:
            seen.add(current_id)
            data = load(current_id)
            if data is None:
                break
            parent_id = data.get("parent_id")
            current_id = str(parent_id) if parent_id else ""
        for child in notes_ref.where(filter=FieldFilter("parent_id", "==", note_id)).stream():
            found.setdefault(child.id, child.to_dict() or {})

    _log_firestore_reads("todo_notes", len(found))
    return list(found.items())


def _subtree_note_documents(uid: str, root_id: str) -> list[tuple[str, dict]]:
    """指定メモとその子孫（ゴミ箱の中は除く）と、置き場所を出すための祖先だけを読む。
    全メモは読まない。読む回数は、そのメモの下にある件数と階層の深さで決まる。"""
    from google.cloud.firestore_v1.base_query import FieldFilter

    notes_ref = get_firestore_client().collection("users").document(uid).collection("notes")
    found: dict[str, dict] = {}
    reads = 0

    snapshot = notes_ref.document(root_id).get()
    reads += 1
    root = (snapshot.to_dict() or {}) if snapshot.exists else None
    if root is None or root.get("deleted"):
        _log_firestore_reads("subtree", reads)
        return []
    found[root_id] = root

    # 祖先（置き場所の表示用）
    current = root.get("parent_id")
    seen = {root_id}
    while current and str(current) not in seen:
        current = str(current)
        seen.add(current)
        parent_snapshot = notes_ref.document(current).get()
        reads += 1
        if not parent_snapshot.exists:
            break
        parent = parent_snapshot.to_dict() or {}
        found[current] = parent
        current = parent.get("parent_id")

    # 子孫（ゴミ箱に入ったメモの下はたどらない。全メモから選ぶ今までの動きと同じ）
    queue = [root_id]
    visited = {root_id}
    while queue:
        parent_id = queue.pop()
        for child in notes_ref.where(filter=FieldFilter("parent_id", "==", parent_id)).stream():
            reads += 1
            data = child.to_dict() or {}
            if data.get("deleted") or child.id in visited:
                continue
            visited.add(child.id)
            found[child.id] = data
            queue.append(child.id)
        reads += 1  # 問い合わせ1回ごとに、結果が0件でも1回分かかる

    _log_firestore_reads("subtree", reads)
    return list(found.items())


def subtree_notes_for_mcp(uid: str, arguments: dict, include_locked: bool) -> list[dict] | None:
    """list_notes で note_id が指定されていて、使い回せる全メモも無いときは、そのメモの下だけを
    読んで返す。それ以外はNone（呼び出し側が全メモを使う）。"""
    root_id = str((arguments or {}).get("note_id") or "").strip()
    if not root_id or _cached_user_note_documents(uid) is not None:
        return None
    documents = [(doc_id, data) for doc_id, data in _subtree_note_documents(uid, root_id) if not data.get("deleted")]
    return build_all_notes_payload(documents, include_locked)


def fetch_incomplete_todos_for_uid(
    uid: str, project: str | None = None, include_locked: bool = False
) -> list[dict]:
    from google.cloud.firestore_v1.base_query import FieldFilter

    user_ref = get_firestore_client().collection("users").document(uid)
    todo_snapshot = (
        user_ref.collection("todos")
        .where(filter=FieldFilter("done", "==", False))
        .stream()
    )
    todo_documents = [(document.id, document.to_dict() or {}) for document in todo_snapshot]
    if not todo_documents:
        return []

    documents = _cached_user_note_documents(uid)
    if documents is None:
        note_ids = sorted({str(data.get("note_id")) for _, data in todo_documents if data.get("note_id")})
        documents = _todo_note_documents(uid, note_ids)
    note_documents = [(doc_id, data) for doc_id, data in documents if not data.get("deleted")]
    return build_incomplete_todo_payload(todo_documents, note_documents, project, include_locked)


def build_all_notes_payload(
    note_documents: list[tuple[str, dict]], include_locked: bool = False
) -> list[dict]:
    """鍵付きメモ（`locked`）は、この利用者が「Claude連携」画面のトグルで許可している
    場合（include_locked=True）だけ本文を含める。既定はタイトルのみ。"""
    notes_by_id = {document_id: data for document_id, data in note_documents}

    entries = []
    for document_id, data in note_documents:
        title = str(data.get("title") or "").strip()
        content = str(data.get("content") or "").strip()
        if not title and not content:
            continue
        locked = bool(data.get("locked"))
        if locked and not include_locked:
            content = ""
        order = data.get("order")
        order = order if isinstance(order, (int, float)) else 0
        path = _ancestor_titles(document_id, notes_by_id)
        entries.append(
            (
                (len(path), path, order, document_id),
                {
                    "id": document_id,
                    "parent_id": data.get("parent_id"),
                    "title": title or "無題",
                    "content": content,
                    "path": path,
                    "locked": locked,
                    "checked": bool(data.get("checked")),
                    "created_at": _serialize_firestore_value(data.get("created_at")),
                },
            )
        )

    entries.sort(key=lambda entry: entry[0])
    return [note for _sort_key, note in entries]


def fetch_all_notes_for_uid(uid: str, include_locked: bool = False) -> list[dict]:
    """このユーザーの全メモを、階層の浅い順に並べて返す（要約などClaude Code側での
    全量把握のための読み取り専用API向け。Todo取得APIと同じ読み取り用トークンを使う）。"""
    note_documents = [(doc_id, data) for doc_id, data in _user_note_documents(uid) if not data.get("deleted")]
    return build_all_notes_payload(note_documents, include_locked)


def _note_ref(uid: str, note_id: str):
    return get_firestore_client().collection("users").document(uid).collection("notes").document(note_id)


def _next_order_for_new_note(uid: str, parent_id: str | None) -> int:
    """アプリ画面のnextOrderForNewNote()と同じ規則（末尾の兄弟 + 1000）で並び順を決める。
    全メモの使い回しがあればそれを使い、無ければ同じ親の下のメモだけを読む。"""
    documents = _cached_user_note_documents(uid)
    if documents is None:
        from google.cloud.firestore_v1.base_query import FieldFilter

        notes_ref = get_firestore_client().collection("users").document(uid).collection("notes")
        documents = [
            (doc.id, doc.to_dict() or {})
            for doc in notes_ref.where(filter=FieldFilter("parent_id", "==", parent_id)).stream()
        ]
        _log_firestore_reads("siblings", max(len(documents), 1))
    max_order = None
    for _, data in documents:
        if data.get("deleted") or data.get("parent_id") != parent_id:
            continue
        order = data.get("order")
        if isinstance(order, (int, float)) and (max_order is None or order > max_order):
            max_order = order
    return int(max_order) + 1000 if max_order is not None else 1000


def create_note_for_uid(
    uid: str, title: str, content: str, parent_id: str | None
) -> dict | None:
    """新しいメモを作成する。parent_idを指定した場合、そのメモが存在し削除もされて
    いなければ子として作成する。parent_idが見つからなければNoneを返す
    （呼び出し元は404扱いにする）。"""
    if parent_id:
        parent_doc = _note_ref(uid, parent_id).get()
        if not parent_doc.exists or (parent_doc.to_dict() or {}).get("deleted"):
            return None

    note_id = secrets.token_hex(6)
    now = datetime.now(timezone.utc).isoformat()
    note = {
        "id": note_id,
        "parent_id": parent_id,
        "title": (title or "").strip()[:120] or "無題",
        "content": content or "",
        "created_at": now,
        "updated_at": now,
        "source_file": None,
        "media": [],
        "pinned": False,
        "checked": False,
        "checked_at": None,
        "locked": False,
        "order": _next_order_for_new_note(uid, parent_id),
    }
    _note_ref(uid, note_id).set(note)
    _forget_user_notes_cache(uid)
    return note


def update_note_for_uid(
    uid: str,
    note_id: str,
    title: str | None,
    content: str | None,
    checked: bool | None = None,
) -> dict | None:
    """指定メモのtitle/content/checkedを更新する。存在しない、または削除済みならNoneを返す。"""
    ref = _note_ref(uid, note_id)
    doc = ref.get()
    if not doc.exists:
        return None
    data = doc.to_dict() or {}
    if data.get("deleted"):
        return None

    updates: dict = {"updated_at": datetime.now(timezone.utc).isoformat()}
    if title is not None:
        updates["title"] = (title or "").strip()[:120] or "無題"
    if content is not None:
        updates["content"] = content or ""
    if checked is not None:
        updates["checked"] = bool(checked)
        updates["checked_at"] = datetime.now(timezone.utc).isoformat() if checked else None
    ref.update(updates)
    _forget_user_notes_cache(uid)
    data.update(updates)
    data["id"] = note_id
    return data


def _collect_note_subtree_ids(uid: str, note_id: str) -> list[str]:
    """指定メモとその子孫（削除済みを除く）のIDを全て集める。"""
    children_by_parent: dict[str | None, list[str]] = {}
    for doc_id, data in _user_note_documents(uid):
        if data.get("deleted"):
            continue
        children_by_parent.setdefault(data.get("parent_id"), []).append(doc_id)

    ids = []
    stack = [note_id]
    while stack:
        current = stack.pop()
        ids.append(current)
        stack.extend(children_by_parent.get(current, []))
    return ids


def subtree_has_locked_note(uid: str, note_id: str) -> bool:
    """指定メモの子孫（削除済みを除く）に鍵付きメモがあるか。
    親を消すと子孫もまとめてゴミ箱へ入るので、鍵付きの子孫がいれば止めるのに使う。"""
    children_by_parent: dict[str | None, list[str]] = {}
    locked_ids: set[str] = set()
    for doc_id, data in _user_note_documents(uid):
        if data.get("deleted"):
            continue
        children_by_parent.setdefault(data.get("parent_id"), []).append(doc_id)
        if data.get("locked"):
            locked_ids.add(doc_id)

    stack = list(children_by_parent.get(note_id, []))
    seen: set[str] = set()
    while stack:
        current = stack.pop()
        if current in seen:
            continue
        seen.add(current)
        if current in locked_ids:
            return True
        stack.extend(children_by_parent.get(current, []))
    return False


class NoteMoveError(Exception):
    """メモの移動が構造上できないときに投げる（移動先が無い、自分の下へ移そうとした等）。"""


def move_note_for_uid(uid: str, note_id: str, new_parent_id: str | None) -> dict | None:
    """メモを別の親メモの下へ移す。new_parent_idがNoneならルート直下へ移す。
    子メモは付いたまま一緒に動く（親子関係は親のparent_idだけで表しているため）。

    メモ自体が存在しない・削除済みならNoneを返す（呼び出し元は404扱いにする）。
    移動先が見つからない場合と、自分自身や自分の子孫の下へ移そうとした場合は
    NoteMoveErrorを投げる。子孫の下へ移すとツリーが輪になって、そのメモの一群が
    どこからも辿れなくなるため。"""
    ref = _note_ref(uid, note_id)
    doc = ref.get()
    if not doc.exists:
        return None
    data = doc.to_dict() or {}
    if data.get("deleted"):
        return None

    if new_parent_id:
        parent_doc = _note_ref(uid, new_parent_id).get()
        if not parent_doc.exists or (parent_doc.to_dict() or {}).get("deleted"):
            raise NoteMoveError("指定された移動先のメモが見つかりません。")
        if new_parent_id in _collect_note_subtree_ids(uid, note_id):
            raise NoteMoveError("自分自身や、その下にあるメモの中へは移せません。")

    if (data.get("parent_id") or None) == new_parent_id:
        data["id"] = note_id
        return data

    updates = {
        "parent_id": new_parent_id,
        "order": _next_order_for_new_note(uid, new_parent_id),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    ref.update(updates)
    _forget_user_notes_cache(uid)
    data.update(updates)
    data["id"] = note_id
    return data


def delete_note_for_uid(uid: str, note_id: str) -> bool:
    """指定メモとその子孫メモを、アプリのゴミ箱と同じ形（deleted=Trueを立てるだけで
    Firestoreのドキュメント自体は消さない）で削除する。アプリ画面のゴミ箱から復元
    できる。存在しない、または既に削除済みなら何もせずFalseを返す。"""
    doc = _note_ref(uid, note_id).get()
    if not doc.exists or (doc.to_dict() or {}).get("deleted"):
        return False

    ids = _collect_note_subtree_ids(uid, note_id)
    db = get_firestore_client()
    notes_ref = db.collection("users").document(uid).collection("notes")
    now = datetime.now(timezone.utc).isoformat()
    batch = db.batch()
    for doc_id in ids:
        batch.update(notes_ref.document(doc_id), {"deleted": True, "deleted_at": now})
    batch.commit()
    _forget_user_notes_cache(uid)
    return True


def mark_todo_done_for_uid(uid: str, todo_id: str) -> bool:
    """指定Todoをdone=Trueにする。対象が存在しなければFalseを返す。
    このTodoの元になっているメモ自体にも、アプリの画面上でチェック済みだと
    分かるようchecked/checked_atを立てる（Todo側だけdoneにしても、メモの
    チェックマークは連動しておらず利用者から見て完了したように見えない
    ため）。"""
    db = get_firestore_client()
    todo_ref = (
        db.collection("users")
        .document(uid)
        .collection("todos")
        .document(todo_id)
    )
    todo_doc = todo_ref.get()
    if not todo_doc.exists:
        return False
    todo_ref.update({"done": True})

    note_id = (todo_doc.to_dict() or {}).get("note_id")
    if note_id:
        note_ref = db.collection("users").document(uid).collection("notes").document(str(note_id))
        note_doc = note_ref.get()
        note_data = (note_doc.to_dict() or {}) if note_doc.exists else {}
        # ゴミ箱のメモは触らない。鍵付きメモは、Claude連携で許可されているときだけチェックを付ける
        # （update_noteでは403になる操作なので、ここだけ抜け道にしない）。
        can_touch_note = (
            note_doc.exists
            and not note_data.get("deleted")
            and (not note_data.get("locked") or get_claude_include_locked_notes(uid))
        )
        if can_touch_note:
            note_ref.update({
                "checked": True,
                "checked_at": datetime.now(timezone.utc).isoformat(),
            })
            _forget_user_notes_cache(uid)
    return True


def _generate_pairing_code() -> str:
    return f"{secrets.randbelow(10 ** _CLAUDE_PAIRING_CODE_LENGTH):0{_CLAUDE_PAIRING_CODE_LENGTH}d}"


class ClaudeConnectionLimitError(RuntimeError):
    """連携できる数の上限に達している。"""


def _read_user_data(uid: str) -> dict:
    doc = get_firestore_client().collection("users").document(uid).get()
    return (doc.to_dict() or {}) if doc.exists else {}


def _load_claude_connections(user_data: dict) -> list[dict]:
    """usersドキュメントから連携の一覧を読む。

    以前は1人につき1組（claude_read_token_hash / claude_write_token_hash）しか
    持てなかった。その頃に連携した人のデータも、ここで一覧の形に読み替えるので、
    再連携しなくてもそのまま使い続けられる。"""
    raw = user_data.get("claude_connections")
    if isinstance(raw, list):
        connections = [dict(item) for item in raw if isinstance(item, dict) and item.get("read_hash")]
        if connections:
            return connections

    read_hash = user_data.get("claude_read_token_hash")
    write_hash = user_data.get("claude_write_token_hash")
    if read_hash and write_hash:
        return [
            {
                "id": str(read_hash)[:8],
                "read_hash": read_hash,
                "write_hash": write_hash,
                "created_at": user_data.get("claude_connected_at"),
            }
        ]
    return []


def _save_claude_connections(uid: str, connections: list[dict]) -> None:
    from firebase_admin import firestore

    payload: dict = {
        "claude_connections": connections,
        # 旧形式のフィールドは一覧へ移したので残さない。
        "claude_read_token_hash": firestore.DELETE_FIELD,
        "claude_write_token_hash": firestore.DELETE_FIELD,
    }
    if connections:
        payload["claude_connected_at"] = connections[-1].get("created_at") or datetime.now(timezone.utc)
    else:
        payload["claude_connected_at"] = firestore.DELETE_FIELD

    get_firestore_client().collection("users").document(uid).set(payload, merge=True)


def _delete_connection_tokens(connection: dict) -> None:
    db = get_firestore_client()
    for field in ("read_hash", "write_hash"):
        token_hash = connection.get(field)
        if token_hash:
            db.collection("api_tokens").document(token_hash).delete()


def _revoke_user_tokens(uid: str) -> None:
    """このユーザーのClaude連携用トークンをすべて失効させる。
    利用者が明示的に「すべての連携を解除」を選んだときだけ呼ぶ。"""
    user_data = _read_user_data(uid)
    for connection in _load_claude_connections(user_data):
        _delete_connection_tokens(connection)
    _save_claude_connections(uid, [])


def live_claude_connections(uid: str) -> list[dict]:
    """いま実際に使える連携だけを返す。

    api_tokens が残っているかまで確認する。ここを usersドキュメントの
    「連携済み」フラグだけで判断すると、鍵が失効しているのに画面には
    「連携済み」と出たままになり、利用者が切れていることに気づけない。"""
    db = get_firestore_client()
    user_data = _read_user_data(uid)
    connections = _load_claude_connections(user_data)

    alive = [
        connection
        for connection in connections
        if db.collection("api_tokens").document(str(connection.get("read_hash"))).get().exists
    ]

    if len(alive) != len(connections):
        # 鍵がもう無い分は一覧からも消して、実態と合わせる。
        _save_claude_connections(uid, alive)

    return alive


def start_claude_connect(uid: str) -> dict:
    """短い引き換えコードだけを発行する。実際のAPIトークンの発行・登録や
    「連携済み」への反映は、コードが実際に引き換えられた時点
    （exchange_pairing_code）まで行わない。コードを生成しただけの時点で
    connected扱いにしてしまうと、Claude Code側にまだコードを渡していない
    のに画面上は「連携済み」と表示され、利用者が誤って古いトークンのまま
    連携完了だと勘違いする（実際には未引き換え＝旧トークンは失効済み）
    という不具合が起きるため。"""
    db = get_firestore_client()

    read_token = secrets.token_urlsafe(32)
    write_token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)

    code = _generate_pairing_code()
    for _ in range(5):
        if not db.collection("pairing_codes").document(code).get().exists:
            break
        code = _generate_pairing_code()
    else:
        raise RuntimeError("ペアリングコードの発行に失敗しました。")

    db.collection("pairing_codes").document(code).set(
        {
            "uid": uid,
            "read_token": read_token,
            "write_token": write_token,
            "expires_at": now + _CLAUDE_PAIRING_CODE_TTL,
        }
    )

    return {"code": code, "expires_in": int(_CLAUDE_PAIRING_CODE_TTL.total_seconds())}


def exchange_pairing_code(code: str) -> dict | None:
    """コードを使い捨てで引き換え、実際にAPIトークンを発行・登録してから返す。
    無効・期限切れならNoneを返す。"""
    db = get_firestore_client()
    doc_ref = db.collection("pairing_codes").document(code)
    doc = doc_ref.get()
    if not doc.exists:
        return None

    data = doc.to_dict() or {}
    doc_ref.delete()  # 成功・失敗にかかわらず、コードは1回きりで使い捨てる

    expires_at = data.get("expires_at")
    if not isinstance(expires_at, datetime):
        return None
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < datetime.now(timezone.utc):
        return None

    uid = data.get("uid")
    read_token = data.get("read_token")
    write_token = data.get("write_token")
    if not uid or not read_token or not write_token:
        return None

    # このコードが実際に引き換えられた今の時点で初めて、トークンを有効化し
    # 「連携済み」にする。
    connection = _activate_claude_tokens(uid, read_token, write_token)
    return {
        "read_token": read_token,
        "write_token": write_token,
        "connection_id": connection["id"],
    }


def _activate_claude_tokens(uid: str, read_token: str, write_token: str) -> dict:
    """新しい連携を1つ追加する。

    **すでにある連携は失効させない。** 以前はここで古いトークンを消していたため、
    登録コマンドをもう一度発行しただけで、動いていた端末の連携が黙って切れていた。
    別の端末を足したいだけの人まで巻き添えになるので、追加だけを行う。
    不要になった鍵は、利用者がアカウント画面から個別に解除する。

    保存するのはハッシュだけで、平文のトークンはサーバーに残さない
    （＝後から再表示できない）。"""
    db = get_firestore_client()
    user_data = _read_user_data(uid)
    connections = _load_claude_connections(user_data)

    if len(connections) >= _MAX_CLAUDE_CONNECTIONS:
        raise ClaudeConnectionLimitError(
            f"連携できるのは{_MAX_CLAUDE_CONNECTIONS}件までです。"
            "アカウント画面で使っていない連携を解除してから、もう一度お試しください。"
        )

    read_hash = hashlib.sha256(read_token.encode("utf-8")).hexdigest()
    write_hash = hashlib.sha256(write_token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    connection = {
        "id": read_hash[:8],
        "read_hash": read_hash,
        "write_hash": write_hash,
        "created_at": now,
    }

    db.collection("api_tokens").document(read_hash).set(
        {"uid": uid, "type": _API_TOKEN_TYPE_READ, "pair_id": connection["id"], "created_at": now}
    )
    db.collection("api_tokens").document(write_hash).set(
        {"uid": uid, "type": _API_TOKEN_TYPE_WRITE, "pair_id": connection["id"], "created_at": now}
    )
    _save_claude_connections(uid, connections + [connection])
    return connection


# 同じ名前の登録がすでにあると `claude mcp add` は "already exists" で失敗する。
# そのときに先に実行してもらう1行。画面にもエラーメッセージにも同じものを出す。
MCP_REMOVE_COMMAND = "claude mcp remove matometokiya -s user"


def build_mcp_add_command(write_token: str) -> str:
    """利用者がターミナルへ貼り付ける1行。--scope user を付けないと、
    実行したフォルダでしか使えない設定になってしまう。"""
    return (
        "claude mcp add --scope user --transport http matometokiya "
        f"{SITE_URL}/mcp "
        f'--header "Authorization: Bearer {write_token}"'
    )


def issue_claude_mcp_command(uid: str) -> dict:
    """ログイン中の本人向けに、その場でトークンを発行してMCP登録コマンドを組み立てる。
    8桁コードを経由しない導線。平文のトークンを渡せるのはこの応答の1回だけ。
    すでにある連携はそのまま残るので、これを押しても他の端末は切れない。"""
    read_token = secrets.token_urlsafe(32)
    write_token = secrets.token_urlsafe(32)
    connection = _activate_claude_tokens(uid, read_token, write_token)
    return {
        "command": build_mcp_add_command(write_token),
        "remove_command": MCP_REMOVE_COMMAND,
        "token": write_token,
        "connection_id": connection["id"],
        "connected_at": connection["created_at"].isoformat(),
    }


def get_claude_connect_status(uid: str) -> str | None:
    doc = get_firestore_client().collection("users").document(uid).get()
    if not doc.exists:
        return None
    connected_at = (doc.to_dict() or {}).get("claude_connected_at")
    return _serialize_firestore_value(connected_at) if connected_at else None


def get_claude_connect_overview(uid: str) -> dict:
    """アカウント画面に出す連携状況。実際に生きている鍵だけを数える。

    「かつて連携した記録はあるのに、生きている鍵が1つもない」場合を
    disconnected として区別する。画面はこのときに、切れていることと
    復旧手順を出す。"""
    user_data = _read_user_data(uid)
    had_connected = bool(user_data.get("claude_connected_at")) or bool(
        user_data.get("claude_connections")
    )
    connections = live_claude_connections(uid)
    return {
        "connected": bool(connections),
        "connection_count": len(connections),
        "max_connections": _MAX_CLAUDE_CONNECTIONS,
        "disconnected": had_connected and not connections,
        "remove_command": MCP_REMOVE_COMMAND,
    }


def get_claude_include_locked_notes(uid: str) -> bool:
    """「Claude連携」画面のトグルで、この利用者が鍵付きメモの本文もClaudeに渡す設定に
    しているかどうか。既定はFalse（渡さない）。"""
    doc = get_firestore_client().collection("users").document(uid).get()
    if not doc.exists:
        return False
    return bool((doc.to_dict() or {}).get("claude_include_locked_notes"))


def set_claude_include_locked_notes(uid: str, include_locked: bool) -> None:
    get_firestore_client().collection("users").document(uid).set(
        {"claude_include_locked_notes": bool(include_locked)}, merge=True
    )


def _design_preview_enabled() -> bool:
    """デザイン確認用のプレビュー。手元で DESIGN_PREVIEW=1 にして起動し、localhost から開いたときだけ有効。
    本物のFirebaseの代わりに偽のログインとブラウザ内のデータを使う（static/js/preview-firebase.js）。"""
    if os.getenv("DESIGN_PREVIEW", "").strip() != "1":
        return False
    host = (request.host or "").split(":")[0]
    return host in {"localhost", "127.0.0.1"}


@app.get("/app")
def index():
    response = make_response(render_template("index.html", design_preview=_design_preview_enabled()))
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


@app.get("/auth/action")
def auth_action():
    response = make_response(render_template("auth_action.html"))
    response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


def proxy_firebase_helper(path: str) -> Response:
    query = request.query_string.decode("utf-8")
    target_url = f"https://{FIREBASE_AUTH_DOMAIN}/{path}"
    if query:
        target_url = f"{target_url}?{query}"

    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in {"host", "content-length", "connection", "accept-encoding"}
    }
    data = request.get_data() if request.method not in {"GET", "HEAD"} else None
    upstream_request = urllib.request.Request(
        target_url,
        data=data,
        headers=headers,
        method=request.method,
    )

    try:
        with urllib.request.urlopen(upstream_request, timeout=15) as upstream:
            body = upstream.read()
            response_headers = {
                key: value
                for key, value in upstream.headers.items()
                if key.lower() not in {"connection", "transfer-encoding", "content-encoding", "content-length"}
            }
            return Response(body, status=upstream.status, headers=response_headers)
    except urllib.error.HTTPError as error:
        body = error.read()
        response_headers = {
            key: value
            for key, value in error.headers.items()
            if key.lower() not in {"connection", "transfer-encoding", "content-encoding", "content-length"}
        }
        return Response(body, status=error.code, headers=response_headers)
    except urllib.error.URLError as error:
        return Response(f"Firebase auth helper proxy failed: {error.reason}", status=502)


@app.route("/__/auth/<path:auth_path>", methods=["GET", "POST", "HEAD", "OPTIONS"])
def firebase_auth_helper(auth_path: str):
    return proxy_firebase_helper(f"__/auth/{auth_path}")


@app.route("/__/firebase/init.json", methods=["GET", "HEAD"])
def firebase_init_json():
    return proxy_firebase_helper("__/firebase/init.json")


# ── SEOページ ─────────────────────────────────────────────────────────────────

@app.get("/")
def seo_landing():
    webapp_jsonld = {
        "@context": "https://schema.org",
        "@type": "WebApplication",
        "name": SITE_NAME,
        "url": f"{SITE_URL}/app",
        "description": (
            "頭の中のアイデアやタスクを、階層型のメモとマインドマップで整理できる無料アプリ。"
            "AIによる自動生成や複数人での共同編集にも対応しています。"
        ),
        "applicationCategory": "ProductivityApplication",
        "operatingSystem": "Web",
        "offers": {
            "@type": "Offer",
            "price": "0",
            "priceCurrency": "JPY",
        },
    }
    return render_template("seo/landing.html", webapp_jsonld=webapp_jsonld, faq_items=FAQ_ITEMS[:3])


@app.get("/how-to-use")
def how_to_use():
    return render_template("seo/how_to_use.html")


@app.get("/faq")
def faq():
    faq_jsonld = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "@type": "Question",
                "name": item["question"],
                "acceptedAnswer": {"@type": "Answer", "text": item["answer"]},
            }
            for item in FAQ_ITEMS
        ],
    }
    return render_template("seo/faq.html", faq_items=FAQ_ITEMS, faq_jsonld=faq_jsonld)


@app.get("/about")
def about():
    return render_template("seo/about.html")


@app.get("/privacy")
def privacy():
    return render_template("seo/privacy.html")


@app.get("/terms")
def terms():
    return render_template("seo/terms.html")


@app.get("/tokushoho")
def tokushoho():
    return render_template("seo/tokushoho.html")


@app.get("/contact")
def contact():
    return render_template("seo/contact.html")


@app.get("/robots.txt")
def robots_txt():
    body = "\n".join([
        "User-agent: *",
        "Allow: /",
        f"Sitemap: {SITE_URL}/sitemap.xml",
        "",
    ])
    return Response(body, mimetype="text/plain")


@app.get("/sitemap.xml")
def sitemap_xml():
    entries = []
    for page in get_public_pages():
        template_path = TEMPLATES_DIR / page["template"]
        try:
            mtime = template_path.stat().st_mtime
        except OSError:
            mtime = datetime.now(tz=timezone.utc).timestamp()
        lastmod = datetime.fromtimestamp(mtime, tz=timezone.utc).strftime("%Y-%m-%d")
        entries.append(
            "<url>"
            f"<loc>{SITE_URL}{page['path']}</loc>"
            f"<lastmod>{lastmod}</lastmod>"
            f"<priority>{page['priority']}</priority>"
            "</url>"
        )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(entries)
        + "</urlset>"
    )
    return Response(xml, mimetype="application/xml")


@app.get("/blog/<slug>")
def blog_post(slug):
    post = BLOG_POSTS_BY_SLUG.get(slug)
    if not post:
        abort(404)
    return render_template(post["template"])


@app.get("/<slug>")
def keyword_page(slug):
    page = KEYWORD_PAGES_BY_SLUG.get(slug)
    if not page:
        abort(404)
    return render_template(page["template"], keyword=page["keyword"])


from google.api_core.exceptions import ResourceExhausted as _FirestoreResourceExhausted


@app.errorhandler(_FirestoreResourceExhausted)
def firestore_quota_exceeded(_error):
    """Firestoreの1日の上限で止まったときは、壊れたように見せず、いつ戻るかを返す。"""
    app.logger.error("Firestoreの1日の読み取り上限に達しました。")
    return jsonify(error=FIRESTORE_QUOTA_MESSAGE), 503, {"Retry-After": "3600"}


@app.errorhandler(413)
def request_too_large(_error):
    return jsonify(error="ファイルサイズは10MB以下にしてください。"), 413


@app.get("/api/v1/todos")
def api_incomplete_todos():
    uid, auth_error = authenticate_todo_api_request()
    if auth_error is not None:
        return auth_error

    project = request.args.get("project")
    if project is not None:
        project = project.strip()
        if not project:
            return jsonify(error="projectは空にできません。"), 400, {"Cache-Control": "no-store"}
        if len(project) > 120:
            return jsonify(error="projectは120文字以内で指定してください。"), 400, {"Cache-Control": "no-store"}

    try:
        todos = fetch_incomplete_todos_for_uid(uid, project, get_claude_include_locked_notes(uid))
    except Exception:
        app.logger.exception("Todo APIでFirestoreの読み取りに失敗しました。")
        return (
            jsonify(error="Todoの取得に失敗しました。"),
            502,
            {"Cache-Control": "no-store"},
        )

    response = jsonify(
        todos=todos,
        count=len(todos),
        project=project,
        read_only=True,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/v1/notes")
def api_all_notes():
    """全メモの一覧を返す（読み取り専用）。Todo取得APIと同じ読み取り用トークンで認証する。
    鍵付きメモの本文は、この利用者が「Claude連携」画面のトグルで許可している場合だけ含める。"""
    uid, auth_error = authenticate_todo_api_request()
    if auth_error is not None:
        return auth_error

    try:
        include_locked = get_claude_include_locked_notes(uid)
        notes = fetch_all_notes_for_uid(uid, include_locked)
    except Exception:
        app.logger.exception("Notes APIでFirestoreの読み取りに失敗しました。")
        return (
            jsonify(error="メモの取得に失敗しました。"),
            502,
            {"Cache-Control": "no-store"},
        )

    response = jsonify(notes=notes, count=len(notes), read_only=True)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/v1/notes")
def api_create_note():
    """新しいメモを作成する（書き込み専用トークン）。"""
    uid, auth_error = authenticate_todo_write_api_request()
    if auth_error is not None:
        return auth_error

    payload = _json_object()
    title = str(payload.get("title") or "")
    content = str(payload.get("content") or "")
    parent_id = payload.get("parent_id")
    parent_id = str(parent_id) if parent_id else None

    try:
        note = create_note_for_uid(uid, title, content, parent_id)
    except Exception:
        app.logger.exception("Notes APIでメモの作成に失敗しました。")
        return jsonify(error="メモの作成に失敗しました。"), 502, {"Cache-Control": "no-store"}

    if note is None:
        return (
            jsonify(error="指定されたparent_idのメモが見つかりません。"),
            404,
            {"Cache-Control": "no-store"},
        )

    response = jsonify(id=note["id"], title=note["title"], content=note["content"], parent_id=note["parent_id"])
    response.headers["Cache-Control"] = "no-store"
    return response, 201


@app.patch("/api/v1/notes/<note_id>")
def api_update_note(note_id):
    """既存メモのtitle/content/checkedを更新する（書き込み専用トークン）。
    鍵付きメモは、この利用者が「Claude連携」画面のトグルで許可していない限り更新できない
    （読み取れないメモをClaudeが書き換えられてしまうのを防ぐため）。"""
    uid, auth_error = authenticate_todo_write_api_request()
    if auth_error is not None:
        return auth_error

    note_id = (note_id or "").strip()
    if not note_id or len(note_id) > 200:
        return jsonify(error="note_idが正しくありません。"), 400, {"Cache-Control": "no-store"}

    payload = _json_object()
    if "title" not in payload and "content" not in payload and "checked" not in payload:
        return (
            jsonify(error="title、content、checkedのいずれかを指定してください。"),
            400,
            {"Cache-Control": "no-store"},
        )
    title = str(payload["title"]) if "title" in payload else None
    content = str(payload["content"]) if "content" in payload else None
    checked = bool(payload["checked"]) if "checked" in payload else None

    try:
        existing = _note_ref(uid, note_id).get()
        if existing.exists and (existing.to_dict() or {}).get("locked") and not get_claude_include_locked_notes(uid):
            return (
                jsonify(error="鍵付きメモです。「Claude連携」設定で許可してから編集してください。"),
                403,
                {"Cache-Control": "no-store"},
            )
        note = update_note_for_uid(uid, note_id, title, content, checked)
    except Exception:
        app.logger.exception("Notes APIでメモの更新に失敗しました。")
        return jsonify(error="メモの更新に失敗しました。"), 502, {"Cache-Control": "no-store"}

    if note is None:
        return jsonify(error="指定されたメモが見つかりません。"), 404, {"Cache-Control": "no-store"}

    response = jsonify(id=note_id, title=note["title"], content=note["content"], checked=bool(note.get("checked")))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/v1/notes/<note_id>/move")
def api_move_note(note_id):
    """メモを別の親メモの下へ移す（書き込み専用トークン）。子メモも付いたまま動く。
    リクエストの`parent_id`にnullを入れるとルート直下へ移す。
    鍵付きメモは、この利用者が「Claude連携」画面のトグルで許可していない限り動かせない。"""
    uid, auth_error = authenticate_todo_write_api_request()
    if auth_error is not None:
        return auth_error

    note_id = (note_id or "").strip()
    if not note_id or len(note_id) > 200:
        return jsonify(error="note_idが正しくありません。"), 400, {"Cache-Control": "no-store"}

    payload = _json_object()
    if "parent_id" not in payload:
        # 省略とnullを区別する。nullは「ルート直下へ移す」という指示なので、
        # 省略時に勝手にルートへ移してしまわないよう、キーの有無で判定する。
        return (
            jsonify(error="parent_idを指定してください（ルート直下へ移す場合はnull）。"),
            400,
            {"Cache-Control": "no-store"},
        )
    new_parent_id = payload["parent_id"]
    new_parent_id = str(new_parent_id).strip() if new_parent_id else None
    if new_parent_id and len(new_parent_id) > 200:
        return jsonify(error="parent_idが正しくありません。"), 400, {"Cache-Control": "no-store"}

    try:
        existing = _note_ref(uid, note_id).get()
        if existing.exists and (existing.to_dict() or {}).get("locked") and not get_claude_include_locked_notes(uid):
            return (
                jsonify(error="鍵付きメモです。「Claude連携」設定で許可してから移動してください。"),
                403,
                {"Cache-Control": "no-store"},
            )
        note = move_note_for_uid(uid, note_id, new_parent_id)
    except NoteMoveError as error:
        return jsonify(error=str(error)), 400, {"Cache-Control": "no-store"}
    except Exception:
        app.logger.exception("Notes APIでメモの移動に失敗しました。")
        return jsonify(error="メモの移動に失敗しました。"), 502, {"Cache-Control": "no-store"}

    if note is None:
        return jsonify(error="指定されたメモが見つかりません。"), 404, {"Cache-Control": "no-store"}

    response = jsonify(id=note_id, title=note["title"], parent_id=note.get("parent_id"))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.delete("/api/v1/notes/<note_id>")
def api_delete_note(note_id):
    """指定メモとその子孫メモを削除する（書き込み専用トークン）。アプリのゴミ箱と同じ
    ソフトデリートで、アプリ画面から復元できる。鍵付きメモは、この利用者が
    「Claude連携」画面のトグルで許可していない限り削除できない。"""
    uid, auth_error = authenticate_todo_write_api_request()
    if auth_error is not None:
        return auth_error

    note_id = (note_id or "").strip()
    if not note_id or len(note_id) > 200:
        return jsonify(error="note_idが正しくありません。"), 400, {"Cache-Control": "no-store"}

    try:
        existing = _note_ref(uid, note_id).get()
        if existing.exists and (existing.to_dict() or {}).get("locked") and not get_claude_include_locked_notes(uid):
            return (
                jsonify(error="鍵付きメモです。「Claude連携」設定で許可してから削除してください。"),
                403,
                {"Cache-Control": "no-store"},
            )
        if existing.exists and subtree_has_locked_note(uid, note_id) and not get_claude_include_locked_notes(uid):
            return (
                jsonify(error="下の階層に鍵付きメモがあるため削除できません。「Claude連携」設定で許可するか、アプリから削除してください。"),
                403,
                {"Cache-Control": "no-store"},
            )
        deleted = delete_note_for_uid(uid, note_id)
    except Exception:
        app.logger.exception("Notes APIでメモの削除に失敗しました。")
        return jsonify(error="メモの削除に失敗しました。"), 502, {"Cache-Control": "no-store"}

    if not deleted:
        return jsonify(error="指定されたメモが見つかりません。"), 404, {"Cache-Control": "no-store"}

    response = jsonify(id=note_id, deleted=True)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/v1/claude-connect/locked-notes-setting")
def api_claude_connect_locked_notes_setting_get():
    """「鍵付きメモの内容もClaude連携で取得できるようにする」設定の現在値を返す。
    ログイン中の本人のみ（Firebase IDトークン認証）。"""
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error

    try:
        include_locked = get_claude_include_locked_notes(uid)
    except Exception:
        app.logger.exception("鍵付きメモ設定の取得に失敗しました。")
        return jsonify(error="設定の取得に失敗しました。"), 502, {"Cache-Control": "no-store"}

    response = jsonify(include_locked=include_locked)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/v1/claude-connect/locked-notes-setting")
def api_claude_connect_locked_notes_setting_post():
    """「鍵付きメモの内容もClaude連携で取得できるようにする」設定を変更する。
    ログイン中の本人のみ（Firebase IDトークン認証）。"""
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error

    payload = _json_object()
    include_locked = bool(payload.get("include_locked"))

    try:
        set_claude_include_locked_notes(uid, include_locked)
    except Exception:
        app.logger.exception("鍵付きメモ設定の更新に失敗しました。")
        return jsonify(error="設定の更新に失敗しました。"), 502, {"Cache-Control": "no-store"}

    response = jsonify(include_locked=include_locked)
    response.headers["Cache-Control"] = "no-store"
    return response


# ── MCPサーバー（Claude Code / Claude Desktop から直接つなぐための入口）──────
# 上のREST API（/api/v1/...）と中身は同じで、入口だけをMCPの作法に合わせたもの。
# これがあると利用者はこのリポジトリをcloneしなくても、
#   claude mcp add --transport http matometokiya <URL>/mcp --header "Authorization: Bearer <トークン>"
# の1コマンドだけで連携できる。

MCP_PROTOCOL_VERSION = "2025-06-18"
MCP_SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MCP_SERVER_INFO = {"name": "matometokiya", "version": "1.0.0"}

# initializeの応答でClaudeへ渡す、このサーバーの使い方。
# リポジトリのCLAUDE.mdはcloneした人にしか届かないので、
# 全利用者に効かせたい方針はここに書く。
MCP_INSTRUCTIONS = """まとめときや（階層メモ帳アプリ）のメモとTodoを操作できます。

最初のふるまい:
連携直後や、この連携について最初に聞かれた時は、いきなりツールを呼ばないでください。
まず「まとめときやと連携できています」と伝えたうえで、次の選択肢を番号付きで出し、
利用者が選んでから対応するツールを呼びます。

  1. メモを読んで、あなたのことを知る（list_notes）
  2. 今日やることを確認する（list_todos）
  3. 新しいメモを作る（create_note）
  4. メモを検索・要約する（list_notes の query で探す）
  5. いらないメモを片付ける（delete_note＝ゴミ箱へ移動）

守ること:
- メモを消す時は、必ず対象を伝えて確認してから delete_note を呼ぶ。同じような名前が
  複数ある時はどれか聞き返す。子メモがある場合は子孫もまとめてゴミ箱へ入ることを先に伝える。
- delete_note は完全削除ではなくゴミ箱への移動で、アプリ画面から復元できる。
  完全削除の手段は用意していない（利用者がアプリのゴミ箱で行う）。
- 鍵付きメモは、利用者がアプリの「Claude連携」設定で許可していない限り、本文が空で返り、
  編集・削除もできない。エラーが返ったらそのまま伝え、回避策を探さない。
- メモの置き場所を変える時は move_note を使う。作り直して元を消す形にしない
  （IDが変わり、子メモが付いてこない）。自分自身や自分の子孫の下へは移せない。
- メモのIDは list_notes の結果に含まれる。利用者はIDではなく名前で話すので、
  まず list_notes で対象を特定する。名前が分かっているときは query で絞り、
  全体を見渡すだけなら titles_only を使う（全メモの本文は大きくなりやすい）。
- 本文に貼られた画像は「data:（画像は省略）」として返る。画像のあるメモの本文は
  MCPからは書き換えられない（題名とチェックは変えられる）。
- 変更はアプリの画面へリアルタイムに反映される。再読み込みを促す必要はない。
"""

# JSON-RPCのエラーコード（仕様で決まっている値）
_JSONRPC_PARSE_ERROR = -32700
_JSONRPC_INVALID_REQUEST = -32600
_JSONRPC_METHOD_NOT_FOUND = -32601
_JSONRPC_INVALID_PARAMS = -32602

_MCP_READ_TOOLS = [
    {
        "name": "list_notes",
        "description": (
            "まとめときやのメモを階層つきで取得する。何も指定しなければ全メモ。"
            "メモを探すときは query や titles_only で絞ると軽い。"
            "本文に貼られた画像は「data:（画像は省略）」に置き換えて返す。"
            "鍵付きメモの本文は、利用者がアプリの「Claude連携」設定で許可している場合だけ含まれる。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "題名・本文・置き場所にこの言葉を含むメモだけ（大文字小文字は区別しない）"},
                "note_id": {"type": "string", "description": "このメモと、その下にある子孫メモだけ"},
                "titles_only": {"type": "boolean", "description": "trueなら本文を外し、題名・置き場所・IDだけ返す"},
                "limit": {"type": "integer", "description": "返す件数の上限"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "list_todos",
        "description": "まとめときやの未完了Todoを取得する。",
        "inputSchema": {
            "type": "object",
            "properties": {"project": {"type": "string", "description": "絞り込むプロジェクト名（省略可）"}},
            "additionalProperties": False,
        },
    },
]

_MCP_WRITE_TOOLS = [
    {
        "name": "create_note",
        "description": "まとめときやに新しいメモを作成する。parent_idを省略するとルート直下に作る。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "メモのタイトル"},
                "content": {"type": "string", "description": "メモの本文"},
                "parent_id": {"type": "string", "description": "親メモのID（省略時はルート直下）"},
            },
            "required": ["title"],
            "additionalProperties": False,
        },
    },
    {
        "name": "update_note",
        "description": "既存メモのタイトル・本文・チェック状態を更新する。指定した項目だけが変わる。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "note_id": {"type": "string", "description": "更新するメモのID"},
                "title": {"type": "string"},
                "content": {"type": "string"},
                "checked": {"type": "boolean", "description": "チェックマークの有無"},
            },
            "required": ["note_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "move_note",
        "description": "メモを別の親メモの下へ移す。子メモも一緒に動く。parent_idを省略するとルート直下へ移す。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "note_id": {"type": "string", "description": "移動するメモのID"},
                "parent_id": {"type": "string", "description": "移動先の親メモのID（省略時はルート直下）"},
            },
            "required": ["note_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "delete_note",
        "description": "メモとその子孫メモをゴミ箱へ移動する。完全削除ではなく、アプリのゴミ箱から復元できる。",
        "inputSchema": {
            "type": "object",
            "properties": {"note_id": {"type": "string", "description": "ゴミ箱へ移すメモのID"}},
            "required": ["note_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "complete_todo",
        "description": "Todoを完了にする。元になっているメモにもチェックが付く。",
        "inputSchema": {
            "type": "object",
            "properties": {"todo_id": {"type": "string", "description": "完了にするTodoのID"}},
            "required": ["todo_id"],
            "additionalProperties": False,
        },
    },
]


class McpToolError(Exception):
    """ツール実行を利用者向けメッセージで失敗させる。"""


def _mcp_unauthorized(message: str):
    return (
        jsonify(error=message),
        401,
        {
            "Cache-Control": "no-store",
            "WWW-Authenticate": 'Bearer realm="matometokiya-mcp"',
        },
    )


def authenticate_mcp_request():
    """MCPはヘッダー1本しか持てないため、読み取り用・書き込み用どちらのトークンでも
    受け付ける。書き込み用トークンの場合だけ、書き込み系ツールも使えるようにする。
    返り値は (uid, 書き込み可否, エラー応答)。"""
    token = _get_bearer_token()
    if token is None:
        return None, False, _mcp_unauthorized("Bearerトークンが必要です。")

    presented_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    admin_uid = _is_valid_admin_token(_TODO_API_WRITE_TOKEN_HASH_ENV, presented_hash)
    if admin_uid:
        return admin_uid, True, None
    admin_uid = _is_valid_admin_token(_TODO_API_TOKEN_HASH_ENV, presented_hash)
    if admin_uid:
        return admin_uid, False, None

    try:
        uid = _lookup_user_token_uid(presented_hash, _API_TOKEN_TYPE_WRITE)
        if uid:
            return uid, True, None
        uid = _lookup_user_token_uid(presented_hash, _API_TOKEN_TYPE_READ)
        if uid:
            return uid, False, None
    except Exception as error:
        app.logger.exception("MCPのトークン確認に失敗しました。")
        return None, False, _token_check_failed_response(error)

    return None, False, _mcp_unauthorized(_CLAUDE_RECONNECT_HINT)


def record_mcp_connected(uid: str) -> None:
    """Claude CodeがMCPでつないできたことを記録する。"""
    get_firestore_client().collection("users").document(uid).set(
        {"claude_mcp_connected_at": datetime.now(timezone.utc)}, merge=True
    )


def get_claude_mcp_connected_at(uid: str) -> str | None:
    doc = get_firestore_client().collection("users").document(uid).get()
    if not doc.exists:
        return None
    value = (doc.to_dict() or {}).get("claude_mcp_connected_at")
    return _serialize_firestore_value(value) if value else None


def mcp_tools_for(can_write: bool):
    return _MCP_READ_TOOLS + _MCP_WRITE_TOOLS if can_write else list(_MCP_READ_TOOLS)


def _mcp_require_unlocked_note(uid: str, note_id: str, action: str):
    """鍵付きメモは、アプリ側でトグルを許可していない限り触らせない
    （読めないメモをClaudeが書き換え・削除できてしまうのを防ぐ）。"""
    existing = _note_ref(uid, note_id).get()
    if existing.exists and (existing.to_dict() or {}).get("locked") and not get_claude_include_locked_notes(uid):
        raise McpToolError(f"鍵付きメモです。アプリの「Claude連携」設定で許可してから{action}してください。")


def _mcp_note_id_arg(arguments: dict) -> str:
    note_id = str(arguments.get("note_id") or "").strip()
    if not note_id or len(note_id) > 200:
        raise McpToolError("note_idを正しく指定してください。")
    return note_id


# メモに貼った画像は、本文の中に data:...;base64,... の文字として入っている。
# 2026-10-18の時点で、本文の約98%（約490万文字）がこれで、MCPで全メモを返すと
# Claudeが読めない大きさになっていた。MCPでは短い印に置き換えて返す。
_INLINE_IMAGE_RE = re.compile(r"data:[a-zA-Z]+/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]+")
_INLINE_IMAGE_MARK = "data:（画像は省略）"


def _strip_inline_images(content: str) -> str:
    return _INLINE_IMAGE_RE.sub(_INLINE_IMAGE_MARK, content or "")


def _count_inline_images(content: str) -> int:
    return len(_INLINE_IMAGE_RE.findall(content or ""))


def filter_notes_for_mcp(notes: list[dict], arguments: dict) -> list[dict]:
    """list_notes の絞り込み。何も指定しなければ全メモ（画像は省略）を返す。
    query：題名・本文・置き場所に含む言葉 ／ note_id：そのメモと子孫だけ ／
    titles_only：本文を外す ／ limit：件数の上限"""
    query = str(arguments.get("query") or "").strip().lower()
    root_id = str(arguments.get("note_id") or "").strip()
    titles_only = bool(arguments.get("titles_only"))
    limit = arguments.get("limit")

    picked = notes
    if root_id:
        keep = {root_id}
        changed = True
        while changed:
            changed = False
            for note in notes:
                if note.get("parent_id") in keep and note["id"] not in keep:
                    keep.add(note["id"])
                    changed = True
        picked = [note for note in picked if note["id"] in keep]
    if query:
        def plain(note):
            text = re.sub(r"<[^>]+>", " ", _strip_inline_images(note.get("content") or ""))
            return " ".join([note.get("title") or "", text, " / ".join(note.get("path") or [])]).lower()
        picked = [note for note in picked if query in plain(note)]
    out = []
    for note in picked:
        item = dict(note)
        if titles_only:
            item.pop("content", None)
        else:
            item["content"] = _strip_inline_images(item.get("content") or "")
        out.append(item)
    # 数字が文字列で届くこともある（"5"）ので、どちらも受ける
    if isinstance(limit, str) and limit.strip().isdigit():
        limit = int(limit.strip())
    if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
        out = out[:limit]
    return out


def run_mcp_tool(uid: str, can_write: bool, name: str, arguments: dict):
    """ツール1個を実行して、Claudeへ返す文字列を組み立てる。
    中身はRESTのAPIと同じ関数を呼ぶだけで、鍵付きメモの扱いなどの安全策も同じ。"""
    if name in {tool["name"] for tool in _MCP_WRITE_TOOLS} and not can_write:
        raise McpToolError("このトークンでは書き込みできません。書き込み用トークンで連携し直してください。")

    if name == "list_notes":
        include_locked = get_claude_include_locked_notes(uid)
        notes = subtree_notes_for_mcp(uid, arguments or {}, include_locked)
        if notes is None:
            notes = fetch_all_notes_for_uid(uid, include_locked)
        notes = filter_notes_for_mcp(notes, arguments or {})
        return json.dumps({"count": len(notes), "notes": notes}, ensure_ascii=False)

    if name == "list_todos":
        project = str(arguments.get("project") or "").strip() or None
        todos = fetch_incomplete_todos_for_uid(uid, project, get_claude_include_locked_notes(uid))
        return json.dumps({"count": len(todos), "todos": todos}, ensure_ascii=False)

    if name == "create_note":
        title = str(arguments.get("title") or "")
        content = str(arguments.get("content") or "")
        parent_id = arguments.get("parent_id")
        parent_id = str(parent_id) if parent_id else None
        note = create_note_for_uid(uid, title, content, parent_id)
        if note is None:
            raise McpToolError("指定されたparent_idのメモが見つかりません。")
        return json.dumps({"id": note["id"], "title": note["title"], "parent_id": note["parent_id"]}, ensure_ascii=False)

    if name == "update_note":
        note_id = _mcp_note_id_arg(arguments)
        if "title" not in arguments and "content" not in arguments and "checked" not in arguments:
            raise McpToolError("title、content、checkedのいずれかを指定してください。")
        _mcp_require_unlocked_note(uid, note_id, "編集")
        if "content" in arguments:
            # list_notes では画像を省いて返すので、それを読んで書き戻すと画像が消える。
            # 画像が減る書き換えは断る（題名とチェックはそのまま変えられる）。
            existing = _note_ref(uid, note_id).get()
            before = _count_inline_images((existing.to_dict() or {}).get("content") if existing.exists else "")
            after_text = str(arguments["content"])
            if before and (_count_inline_images(after_text) < before or _INLINE_IMAGE_MARK in after_text):
                raise McpToolError(
                    "このメモには画像が貼ってあります。本文を書き換えると画像が消えるため、"
                    "MCPからは本文を変更できません（題名とチェックは変更できます）。"
                    "本文はアプリの画面で直してください。"
                )
        title = str(arguments["title"]) if "title" in arguments else None
        content = str(arguments["content"]) if "content" in arguments else None
        checked = bool(arguments["checked"]) if "checked" in arguments else None
        note = update_note_for_uid(uid, note_id, title, content, checked)
        if note is None:
            raise McpToolError("指定されたメモが見つかりません。")
        return json.dumps(
            {"id": note_id, "title": note["title"], "checked": bool(note.get("checked"))},
            ensure_ascii=False,
        )

    if name == "move_note":
        note_id = _mcp_note_id_arg(arguments)
        _mcp_require_unlocked_note(uid, note_id, "移動")
        parent_id = arguments.get("parent_id")
        parent_id = str(parent_id) if parent_id else None
        try:
            note = move_note_for_uid(uid, note_id, parent_id)
        except NoteMoveError as error:
            raise McpToolError(str(error)) from error
        if note is None:
            raise McpToolError("指定されたメモが見つかりません。")
        return json.dumps(
            {"id": note_id, "title": note["title"], "parent_id": note.get("parent_id")},
            ensure_ascii=False,
        )

    if name == "delete_note":
        note_id = _mcp_note_id_arg(arguments)
        _mcp_require_unlocked_note(uid, note_id, "削除")
        if subtree_has_locked_note(uid, note_id) and not get_claude_include_locked_notes(uid):
            raise McpToolError("下の階層に鍵付きメモがあるため削除できません。アプリの「Claude連携」設定で許可するか、アプリから削除してください。")
        if not delete_note_for_uid(uid, note_id):
            raise McpToolError("指定されたメモが見つかりません。")
        return json.dumps({"id": note_id, "moved_to_trash": True}, ensure_ascii=False)

    if name == "complete_todo":
        todo_id = str(arguments.get("todo_id") or "").strip()
        if not todo_id or len(todo_id) > 200:
            raise McpToolError("todo_idを正しく指定してください。")
        if not mark_todo_done_for_uid(uid, todo_id):
            raise McpToolError("指定されたTodoが見つかりません。")
        return json.dumps({"id": todo_id, "done": True}, ensure_ascii=False)

    raise McpToolError(f"未知のツールです: {name}")


def _mcp_result(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _mcp_error(request_id, code: int, message: str):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def handle_mcp_message(uid: str, can_write: bool, message):
    """JSON-RPCメッセージ1件を処理する。通知（idなし）の場合はNoneを返す。"""
    if not isinstance(message, dict):
        return _mcp_error(None, _JSONRPC_INVALID_REQUEST, "リクエストの形式が正しくありません。")

    method = message.get("method")
    request_id = message.get("id")
    params = message.get("params") if isinstance(message.get("params"), dict) else {}
    is_notification = "id" not in message

    if method == "initialize":
        # 画面側が「登録コマンドが実際に使われたか」を判定できるよう、
        # Claude Codeがつないできた時刻を残す（失敗しても応答は返す）。
        try:
            record_mcp_connected(uid)
        except Exception:
            app.logger.exception("MCP接続時刻の記録に失敗しました。")
        requested = str(params.get("protocolVersion") or "")
        version = requested if requested in MCP_SUPPORTED_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSION
        return _mcp_result(request_id, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": MCP_SERVER_INFO,
            "instructions": MCP_INSTRUCTIONS,
        })

    if is_notification:
        # notifications/initialized など。応答してはいけない。
        return None

    if method == "ping":
        return _mcp_result(request_id, {})

    if method == "tools/list":
        return _mcp_result(request_id, {"tools": mcp_tools_for(can_write)})

    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if not name:
            return _mcp_error(request_id, _JSONRPC_INVALID_PARAMS, "ツール名が指定されていません。")
        try:
            text = run_mcp_tool(uid, can_write, name, arguments)
        except McpToolError as error:
            return _mcp_result(request_id, {
                "content": [{"type": "text", "text": str(error)}],
                "isError": True,
            })
        except Exception as error:
            app.logger.exception("MCPツールの実行に失敗しました。")
            message = FIRESTORE_QUOTA_MESSAGE if _is_firestore_quota_error(error) else "処理に失敗しました。時間をおいて試してください。"
            return _mcp_result(request_id, {
                "content": [{"type": "text", "text": message}],
                "isError": True,
            })
        return _mcp_result(request_id, {"content": [{"type": "text", "text": text}], "isError": False})

    return _mcp_error(request_id, _JSONRPC_METHOD_NOT_FOUND, f"未対応のメソッドです: {method}")


_MCP_MAX_BATCH = 20


@app.post("/mcp")
def api_mcp():
    """MCP（Model Context Protocol）のHTTP入口。Claude Codeから
    `claude mcp add --transport http` で登録して使う。"""
    uid, can_write, auth_error = authenticate_mcp_request()
    if auth_error is not None:
        return auth_error
    if not claude_connect_allowed(uid):
        return jsonify(error=CLAUDE_PLAN_REQUIRED_MESSAGE), 402, {"Cache-Control": "no-store"}

    payload = request.get_json(silent=True)
    if payload is None:
        return jsonify(_mcp_error(None, _JSONRPC_PARSE_ERROR, "JSONを解釈できませんでした。")), 400

    messages = payload if isinstance(payload, list) else [payload]
    if len(messages) > _MCP_MAX_BATCH:
        # 1回のリクエストで全メモの読み込みを何千回もさせないための上限
        return jsonify(_mcp_error(None, _JSONRPC_INVALID_REQUEST, f"一度に送れるのは{_MCP_MAX_BATCH}件までです。")), 400
    responses = [response for response in (handle_mcp_message(uid, can_write, m) for m in messages) if response]

    if not responses:
        # 通知だけだった場合は本文なしで受領を返す。
        return "", 202, {"Cache-Control": "no-store"}

    body = responses if isinstance(payload, list) else responses[0]
    response = jsonify(body)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/mcp")
@app.delete("/mcp")
def api_mcp_unsupported_methods():
    """サーバー発のSSEストリームやセッション終了には対応していない。"""
    return jsonify(error="POSTのみ対応しています。"), 405, {"Allow": "POST"}


@app.post("/api/v1/todos/<todo_id>/complete")
def api_complete_todo(todo_id):
    uid, auth_error = authenticate_todo_write_api_request()
    if auth_error is not None:
        return auth_error

    todo_id = (todo_id or "").strip()
    if not todo_id or len(todo_id) > 200:
        return jsonify(error="todo_idが正しくありません。"), 400, {"Cache-Control": "no-store"}

    try:
        found = mark_todo_done_for_uid(uid, todo_id)
    except Exception:
        app.logger.exception("Todo APIでFirestoreの書き込みに失敗しました。")
        return (
            jsonify(error="Todoの更新に失敗しました。"),
            502,
            {"Cache-Control": "no-store"},
        )

    if not found:
        return jsonify(error="指定されたTodoが見つかりません。"), 404, {"Cache-Control": "no-store"}

    response = jsonify(id=todo_id, done=True)
    response.headers["Cache-Control"] = "no-store"
    return response


# ── Claudeに任せる（持ち主本人だけ） ────────────────────────────────────────
# まとめときやの中でチャットする。裏ではClaude Codeのクラウド実行（routine）をAPIで起動し、
# 途中経過と結果は、起動ごとの使い捨ての鍵で /api/v1/agent/report に返してもらう。
# routineは会話を引き継げないので、続きの指示にはこれまでのやりとりを添える。
# 起動した作業を外から止めるAPIは無いので、中断は「次の報告への返事で、やめるように伝える」形にする。
# Claudeを動かす部分は fire_claude_routine だけ（公開するときはここを差し替える）。
# 画面と会話の記録は利用者ごとに分けてある。今使えるのは持ち主だけ。
_AGENT_URL_PREFIX = "https://api.anthropic.com/v1/claude_code/routines/"
_AGENT_TEXT_MAX = 20000
_AGENT_REPORT_MAX = 12000
_AGENT_HISTORY_CHARS = 30000
_AGENT_MESSAGES_MAX = 200
_AGENT_CHATS_MAX = 30
_AGENT_RUN_TTL = timedelta(hours=2)
_AGENT_STALE_AFTER = timedelta(minutes=20)
_AGENT_NO_STORE = {"Cache-Control": "no-store"}
_AGENT_FILES_MAX = 3
# リポジトリごとのスキル（各リポジトリの .claude/skills にあるもの）。
# 2つ目の一覧は、鍵・サーバー・Gmail・ブラウザ・このMacが要り、クラウドでは手順の一部しかできないもの
_AGENT_SKILLS = {
    "RakuYade-management": ({
        "todo": "今やることの確認・追加・完了",
        "meeting": "今日の会議記録を作る",
        "zenn-article": "Zenn記事を書く",
        "sidejob": "副業の案件の判定・提案文",
        "adsense": "AdSense審査の状況と点検",
        "roadmap-app": "アプリのロードマップ",
        "roadmap-me": "自分のロードマップ",
        "roadmap-rakuyade": "RakuYade全体のロードマップ",
        "slide-style": "スライドを作る",
    }, {
        "zenn-diary": "成長日記の材料をまとめる",
        "day-start": "1日の始め",
        "day-end": "1日の終わり",
        "week-start": "週の始め",
        "week-end": "週の終わり",
        "month-start": "月の始め",
        "month-end": "月の終わり",
        "changelog": "ホームページの更新情報",
        "push-management": "記録をpushする",
        "matome-todo": "まとめときやのTodoを片づける",
        "ga4": "GA4の数値を記録する",
        "gmail-check": "外部からの返事を確認する",
        "app-health": "全アプリの死活確認",
        "deploy": "本番反映",
        "seo-check": "SEO点検",
        "seo-ready": "SEOの検査に出せる状態にする",
        "seo-result": "SEOの結果確認",
    }),
    "note": ({
        "free-ideas": "無料記事のタイトル案を10個",
        "paid-ideas": "有料記事のタイトル案を10個",
        "ai-news-ideas": "最新AIニュースから記事案",
        "free-article": "無料記事を書く",
        "paid-article": "有料記事を書く",
        "account-strategy": "アカウント分析と今後の戦略",
    }, {
        "thumbnail-generate": "サムネを作る",
        "thumbnail-organize": "サムネ画像を整理する",
        "note-draft": "noteに下書き保存する",
        "tieup-find": "タイアップの営業先を探す",
        "tieup-5": "営業5社を一気に進める",
        "tieup-outreach": "営業メールを作る",
        "tieup-global": "海外への営業",
        "tieup-inbox": "返信を確認して返す",
        "tieup-prep": "案件の準備",
        "tieup-article": "PR記事を書く",
        "tieup-billing": "お礼・請求・入金確認",
        "tieup-renewal": "次の1本を提案する",
        "tieup-status": "案件の状況まとめ",
    }),
}


def _agent_skills(repo: str) -> list[dict]:
    full, partial = _AGENT_SKILLS.get(repo, ({}, {}))
    return ([{"name": name, "label": label} for name, label in full.items()]
            + [{"name": name, "label": f"（一部だけ）{label}"} for name, label in partial.items()])


def _agent_skill_note(text: str, repo: str) -> str:
    match = re.match(r"/([a-z0-9-]+)(?=\s|$)", text)
    if not match or match.group(1) not in [item["name"] for item in _agent_skills(repo)]:
        return ""
    return f"""
## 使うスキル
{repo} の .claude/skills/{match.group(1)}/SKILL.md を読み、その手順に従います。
手順にある /Users/ で始まる場所は、このリポジトリの中の同じ場所に読み替えます。
クラウドでできない手順（鍵・MCP・ブラウザ操作・外部の取得が要るもの）は飛ばして、飛ばしたと結果に書きます。
手順にpushやmainへの反映があっても、claude/ の枝までにします。
作った文章は、結果にも本文を載せます。
"""


def _agent_repo_names(env: str) -> list[str]:
    names = [name.strip() for name in os.getenv(env, "").split(",")]
    return [name for name in names if re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name)]


# アプリは数が多く起動が遅いので、別のroutineに分ける（全体管理とnoteの速さを保つ）
def _agent_app_routine() -> tuple[str, str] | None:
    url = os.getenv("CLAUDE_ROUTINE_APPS_FIRE_URL", "").strip()
    token = os.getenv("CLAUDE_ROUTINE_APPS_FIRE_TOKEN", "").strip()
    return (url, token) if token and url.startswith(_AGENT_URL_PREFIX) else None


def _agent_app_repos() -> list[str]:
    return _agent_repo_names("CLAUDE_AGENT_APP_REPOS") if _agent_app_routine() else []


def _agent_repos() -> list[dict]:
    """選べるリポジトリ。routineに入れて、GitHubで許可したものを.envに並べる（先頭が初期値）。"""
    names = _agent_repo_names("CLAUDE_AGENT_REPOS") or ["RakuYade-management"]
    names += [name for name in _agent_app_repos() if name not in names]
    return [{"name": name, "skills": _agent_skills(name)} for name in names]


def _agent_app_note(repo: str) -> str:
    if repo not in _agent_app_repos():
        return ""
    return f"""
## アプリのコードを直すときの決まり
- 最初に {repo} の CLAUDE.md と README を読みます（あれば）
- テストがあれば実行し、結果を書きます。実行できなかったときは、そう書きます
- 変更は claude/ の枝にpushするまでです。mainへの反映と本番への反映はしません
- ファイルを変えた結果の最後に「本番にはまだ入っていません。MacのClaudeに『{repo}を反映して』と伝えてください」と書きます
"""
_AGENT_FILES_BYTES = 10 * 1024 * 1024
# 添付は鍵の期限までサーバーに置き、その鍵を持つクラウドのClaudeだけが取り出せる
_AGENT_FILES_DIR = Path(__file__).resolve().parent / "uploads" / "agent"


def _agent_read_uploads() -> list[tuple[str, bytes]]:
    uploads = [upload for upload in request.files.getlist("files") if upload.filename]
    if len(uploads) > _AGENT_FILES_MAX:
        raise ValueError(f"添付は{_AGENT_FILES_MAX}個までです。")
    files, total = [], 0
    for upload in uploads:
        data = upload.read(_AGENT_FILES_BYTES + 1)
        total += len(data)
        if total > _AGENT_FILES_BYTES:
            raise ValueError("添付は合わせて10MBまでです。")
        # 名前はそのままコマンドの例に載せるので、使える文字を絞る
        name = upload.filename.replace("\\", "/").rsplit("/", 1)[-1]
        name = re.sub(r"[^\w.\-]+", "_", name).lstrip(".-")[-80:] or "file"
        files.append((name, data))
    return files


def _agent_clean_files() -> None:
    limit = datetime.now(timezone.utc).timestamp() - _AGENT_RUN_TTL.total_seconds()
    if not _AGENT_FILES_DIR.is_dir():
        return
    for folder in _AGENT_FILES_DIR.iterdir():
        if folder.is_dir() and folder.stat().st_mtime < limit:
            shutil.rmtree(folder, ignore_errors=True)


def _agent_save_files(files: list[tuple[str, bytes]]) -> list[dict]:
    _agent_clean_files()
    if not files:
        return []
    folder = secrets.token_hex(16)
    (_AGENT_FILES_DIR / folder).mkdir(parents=True)
    saved = []
    for index, (name, data) in enumerate(files):
        (_AGENT_FILES_DIR / folder / f"{index}").write_bytes(data)
        saved.append({"name": name, "path": f"{folder}/{index}"})
    return saved


def _agent_config(uid: str) -> tuple[str, str] | None:
    owner = (os.getenv("CLAUDE_AGENT_OWNER_UID", "").strip()
             or os.getenv(_TODO_API_UID_ENV, "").strip())
    url = os.getenv("CLAUDE_ROUTINE_FIRE_URL", "").strip()
    token = os.getenv("CLAUDE_ROUTINE_FIRE_TOKEN", "").strip()
    if not owner or uid != owner or not token or not url.startswith(_AGENT_URL_PREFIX):
        return None
    return url, token


def _agent_chats_ref(uid: str):
    return get_firestore_client().collection("users").document(uid).collection("agent_chats")


def _agent_token_ref(run_token: str):
    # 鍵そのものは保存せず、ハッシュを名前にする
    digest = hashlib.sha256(run_token.encode("utf-8")).hexdigest()
    return get_firestore_client().collection("agent_run_tokens").document(digest)


def _agent_token_ref_by_key(run_key: str):
    return get_firestore_client().collection("agent_run_tokens").document(run_key)


def _agent_append(chat_ref, message: dict, **fields) -> None:
    from google.cloud.firestore import ArrayUnion

    chat_ref.update({"messages": ArrayUnion([message]), "updated_at": message["at"], **fields})


def _agent_message(role: str, text: str) -> dict:
    return {"id": secrets.token_hex(8), "role": role, "text": text,
            "at": datetime.now(timezone.utc).isoformat()}


def _agent_status(chat: dict) -> str:
    status = str(chat.get("status") or "done")
    if status == "running":
        try:
            started = datetime.fromisoformat(str(chat.get("run_started_at")))
        except ValueError:
            return "stale"
        if datetime.now(timezone.utc) - started > _AGENT_STALE_AFTER:
            return "stale"
    return status


def _agent_payload(history: list[dict], text: str, report_url: str, run_token: str,
                   files: list[dict] | None = None, repo: str = "") -> str:
    names = {"user": "持ち主", "result": "あなたの返事", "question": "あなたの質問", "stopped": "中断"}
    lines: list[str] = []
    size = 0
    for message in reversed(history):
        name = names.get(message.get("role"))
        if name is None:
            continue
        line = f"[{name}]\n{message.get('text', '')}"
        size += len(line)
        if size > _AGENT_HISTORY_CHARS:
            break
        lines.append(line)
    past = "\n\n".join(reversed(lines)) or "（なし）"
    attached = ""
    if files:
        files_url = report_url.rsplit("/", 1)[0] + "/files"
        commands = "\n".join(
            f'curl -sS --create-dirs -o "/tmp/attach/{index}_{item["name"]}" '
            f'-H "Authorization: Bearer {run_token}" {files_url}/{index}'
            for index, item in enumerate(files))
        attached = f"""
## 添付ファイル（結果を送る前に取り出して読む。リポジトリには入れない）
{commands}
"""
    return f"""## 返事の送り先
持ち主はまとめときやのチャット画面だけを見ています。この会話画面は見ません。
次のコマンドで送った内容だけが持ち主に届きます。

curl -sS -X POST {report_url} \\
  -H "Authorization: Bearer {run_token}" -H "Content-Type: application/json" \\
  --data-binary @report.json

report.json はリポジトリの外（/tmp）に作り、 {{"kind": "...", "text": "..."}} の形にします。
- kind="progress"：作業の区切りごとに1回。今何をしていて、なぜそうするかを1〜2文で。最初の作業の前にも送る
- kind="question"：指示の意味が分からないとき。質問を送って終わる
- kind="result"：最後に必ず1回。結論を先に。ファイルを変えたときは枝の名前も書く
textはふつうの日本語にします。鍵やパスワードは書きません。

## 中断
持ち主はチャット画面から作業を中断できます。送るたびに、返ってきた内容を確かめます。
{{"stop": true}} が返ったら、直ちに作業をやめて終わります。commitもpushもせず、続けて送りません。
ファイルを変える前と、commit・pushする直前には、必ずprogressを送って返事を確かめます。
返事が {{"ok": true}} でないときは、変更を進めません。

## 指示の読み取り方
指示はスマホから打った短い話し言葉です。「ぼくの第1希望は」のように「は」で終わる文は質問です。
聞き返す前に、これまでの会話とリポジトリの記録（今やること.md、就活、判断記録など）を検索して答えを探します。
推測で答えた部分はそう書きます。どうしても分からないときと、ファイルを変える内容があいまいなときだけ質問します。

## これまでの会話（前の作業の続きです。枝の名前があれば、その枝を取り込んでから続ける）
{past}

## 対象リポジトリ
{repo or "指定なし"}
指示はこのリポジトリについてのものです。ファイルを変えるのはこのリポジトリだけにします。

## 今回の指示
{text}
{_agent_app_note(repo)}{_agent_skill_note(text, repo)}{attached}"""


def fire_claude_routine(url: str, token: str, text: str) -> str:
    """routineを1回起動して、会話を開くURLを返す（届かないときの確認用）。"""
    fire_request = urllib.request.Request(
        url,
        data=json.dumps({"text": text}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(fire_request, timeout=20) as response:
        body = json.load(response)
    session_id = str(body.get("claude_code_session_id") or "")
    if session_id.startswith("cse_"):
        return "https://claude.ai/code/session_" + session_id[len("cse_"):]
    session_url = str(body.get("claude_code_session_url") or "")
    if not session_url.startswith("https://claude.ai/"):
        raise ValueError("unexpected response")
    return session_url


def _agent_owner():
    """(uid, routineの設定, エラー応答) を返す。持ち主以外には機能が無いように見せる。"""
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return None, None, auth_error
    config = _agent_config(uid)
    if config is None:
        return uid, None, (jsonify(error="見つかりません。"), 404, _AGENT_NO_STORE)
    return uid, config, None


@app.get("/api/v1/agent/chats")
def api_agent_chats():
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error
    if _agent_config(uid) is None:
        return jsonify(enabled=False, chats=[], repos=[]), 200, _AGENT_NO_STORE
    query = _agent_chats_ref(uid).order_by("updated_at", direction="DESCENDING").limit(_AGENT_CHATS_MAX)
    chats = []
    for document in query.stream():
        data = document.to_dict() or {}
        chats.append({"id": document.id, "title": str(data.get("title") or ""),
                      "updated_at": str(data.get("updated_at") or "")})
    return jsonify(enabled=True, chats=chats, repos=_agent_repos()), 200, _AGENT_NO_STORE


@app.get("/api/v1/agent/chats/<chat_id>")
def api_agent_chat(chat_id: str):
    uid, _, error = _agent_owner()
    if error is not None:
        return error
    snapshot = _agent_chats_ref(uid).document(chat_id).get()
    if not snapshot.exists:
        return jsonify(error="会話が見つかりません。"), 404, _AGENT_NO_STORE
    chat = snapshot.to_dict() or {}
    return jsonify(id=chat_id, status=_agent_status(chat), messages=chat.get("messages") or [],
                   repo=str(chat.get("repo") or ""),
                   session_url=str(chat.get("session_url") or "")), 200, _AGENT_NO_STORE


@app.post("/api/v1/agent/messages")
def api_agent_send():
    uid, config, error = _agent_owner()
    if error is not None:
        return error

    payload = (_json_object()) if request.is_json else request.form
    text = str(payload.get("text") or "").strip()
    chat_id = str(payload.get("chat_id") or "").strip()
    try:
        uploads = _agent_read_uploads()
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    if not text and uploads:
        text = "添付ファイルの内容を確認してください。"
    if not text:
        return jsonify(error="指示を入力してください。"), 400
    if len(text) > _AGENT_TEXT_MAX:
        return jsonify(error=f"指示は{_AGENT_TEXT_MAX}文字までです。"), 400
    if chat_id and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", chat_id):
        return jsonify(error="会話が見つかりません。"), 404
    repos = [item["name"] for item in _agent_repos()]
    repo = str(payload.get("repo") or "").strip() or repos[0]
    if repo not in repos:
        return jsonify(error="そのリポジトリは選べません。"), 400

    shown = "\n".join([text] + [f"📎 {name}" for name, _ in uploads])
    message = _agent_message("user", shown)
    history: list[dict] = []
    if chat_id:
        chat_ref = _agent_chats_ref(uid).document(chat_id)
        snapshot = chat_ref.get()
        if not snapshot.exists:
            return jsonify(error="会話が見つかりません。"), 404
        chat = snapshot.to_dict() or {}
        if _agent_status(chat) == "running":
            return jsonify(error="前の指示の返事を待っています。"), 409
        history = chat.get("messages") or []
        if chat.get("repo") and chat["repo"] != repo:
            return jsonify(error="対象を変えるときは、新しい会話にしてください。"), 400
        if len(history) >= _AGENT_MESSAGES_MAX:
            return jsonify(error="この会話は長くなりすぎました。新しい会話にしてください。"), 400
    else:
        chat_ref = _agent_chats_ref(uid).document()
        chat_ref.set({"title": text.splitlines()[0][:60], "messages": [],
                      "created_at": message["at"], "updated_at": message["at"]})

    if repo in _agent_app_repos():
        config = _agent_app_routine()
    files = _agent_save_files(uploads)
    run_token = secrets.token_urlsafe(32)
    token_ref = _agent_token_ref(run_token)
    token_ref.set({
        "uid": uid, "chat_id": chat_ref.id, "closed": False, "files": files,
        "expires_at": datetime.now(timezone.utc) + _AGENT_RUN_TTL,
    })
    _agent_append(chat_ref, message, status="running", run_started_at=message["at"], session_url="",
                  repo=repo, run_key=token_ref.id)

    report_url = os.getenv("CLAUDE_AGENT_REPORT_URL", "").strip() or \
        "https://matome.webtool-labs.com/api/v1/agent/report"
    try:
        session_url = fire_claude_routine(
            config[0], config[1], _agent_payload(history, text, report_url, run_token, files, repo))
    except urllib.error.HTTPError as exc:
        app.logger.error("Claudeの起動に失敗しました。status=%s", exc.code)
        reason = {
            401: "Claudeの鍵が合いません。トークンを発行し直してください。",
            429: "Claudeの利用回数の上限です。時間をおいて試してください。",
        }.get(exc.code, "Claudeを起動できませんでした。")
        _agent_append(chat_ref, _agent_message("error", reason), status="done")
    except Exception:
        # 通信が切れた場合などは、起動できていることもある。返事が来れば受け取る
        app.logger.exception("Claudeの起動の結果が分かりませんでした。")
        _agent_append(chat_ref, _agent_message(
            "error", "起動できたか分かりません。少し待って返事が無ければ送り直してください。"), status="done")
    else:
        chat_ref.update({"session_url": session_url})
    return jsonify(chat_id=chat_ref.id), 200, _AGENT_NO_STORE


@app.post("/api/v1/agent/chats/<chat_id>/stop")
def api_agent_stop(chat_id: str):
    """作業中の指示を中断する。以後の報告は受け付けず、次の報告への返事でやめるように伝える。"""
    uid, _, error = _agent_owner()
    if error is not None:
        return error
    chat_ref = _agent_chats_ref(uid).document(chat_id)
    snapshot = chat_ref.get()
    if not snapshot.exists:
        return jsonify(error="会話が見つかりません。"), 404, _AGENT_NO_STORE
    chat = snapshot.to_dict() or {}
    if _agent_status(chat) == "done":
        return jsonify(ok=True, stopped=False), 200, _AGENT_NO_STORE
    run_key = str(chat.get("run_key") or "")
    if run_key:
        token_ref = _agent_token_ref_by_key(run_key)
        if token_ref.get().exists:
            token_ref.update({"cancelled": True})
    _agent_append(chat_ref, _agent_message("stopped", "中断しました。"), status="done")
    return jsonify(ok=True, stopped=True), 200, _AGENT_NO_STORE


def _agent_stopped_response():
    return jsonify(stop=True, error="持ち主が中断しました。commitもpushもせず、作業を終えてください。"), 409, _AGENT_NO_STORE


def _agent_run():
    """起動ごとの鍵を確かめて、(鍵の置き場所, 中身) を返す。使えなければ None。"""
    run_token = _get_bearer_token()
    if not run_token:
        return None
    token_ref = _agent_token_ref(run_token)
    snapshot = token_ref.get()
    data = (snapshot.to_dict() or {}) if snapshot.exists else {}
    if not data or data.get("closed") or data["expires_at"] < datetime.now(timezone.utc):
        return None
    return token_ref, data


@app.get("/api/v1/agent/files/<int:index>")
def api_agent_file(index: int):
    run = _agent_run()
    if run is None:
        return jsonify(error="鍵が使えません。"), 401
    if run[1].get("cancelled"):
        return _agent_stopped_response()
    files = run[1].get("files") or []
    path = _AGENT_FILES_DIR / files[index]["path"] if index < len(files) else None
    if path is None or not path.is_file():
        return jsonify(error="ファイルがありません。"), 404
    return Response(path.read_bytes(), mimetype="application/octet-stream", headers=_AGENT_NO_STORE)


@app.post("/api/v1/agent/report")
def api_agent_report():
    """クラウドのClaudeからの返事。ログインではなく、起動ごとの鍵で受ける。"""
    run = _agent_run()
    if run is None:
        return jsonify(error="鍵が使えません。"), 401
    token_ref, data = run
    if data.get("cancelled"):
        return _agent_stopped_response()

    payload = _json_object()
    kind = str(payload.get("kind") or "")
    text = str(payload.get("text") or "").strip()
    if kind not in ("progress", "question", "result") or not text:
        return jsonify(error="kindとtextを確認してください。"), 400
    chat_ref = _agent_chats_ref(data["uid"]).document(data["chat_id"])
    chat_snapshot = chat_ref.get()
    if not chat_snapshot.exists:
        return jsonify(error="会話が見つかりません。"), 404
    count = len((chat_snapshot.to_dict() or {}).get("messages") or [])
    if kind == "progress" and count >= _AGENT_MESSAGES_MAX:
        return jsonify(error="途中経過が多すぎます。resultを送ってください。"), 429
    message = _agent_message(kind, text[:_AGENT_REPORT_MAX])
    if kind == "progress":
        _agent_append(chat_ref, message)
    else:
        _agent_append(chat_ref, message, status="done")
        token_ref.update({"closed": True})
    return jsonify(ok=True), 200, _AGENT_NO_STORE


@app.post("/api/v1/claude-connect/start")
def api_claude_connect_start():
    """ログイン中のユーザー用に、Claude Code連携のペアリングコードを発行する。"""
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error
    if not claude_connect_allowed(uid):
        return jsonify(error=CLAUDE_PLAN_REQUIRED_MESSAGE, upgrade=True), 402, {"Cache-Control": "no-store"}

    try:
        result = start_claude_connect(uid)
    except Exception:
        app.logger.exception("Claude連携の開始に失敗しました。")
        return (
            jsonify(error="連携の開始に失敗しました。時間をおいて再度お試しください。"),
            502,
            {"Cache-Control": "no-store"},
        )

    response = jsonify(**result)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/v1/claude-connect/mcp-command")
def api_claude_connect_mcp_command():
    """MCP登録コマンド（トークン入り）を発行して返す。ログイン中の本人のみ。
    呼ぶたびに新しいトークンを発行し、それまでのトークンは失効する。"""
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error

    if not claude_connect_allowed(uid):
        return jsonify(error=CLAUDE_PLAN_REQUIRED_MESSAGE, upgrade=True), 402, {"Cache-Control": "no-store"}

    try:
        result = issue_claude_mcp_command(uid)
    except ClaudeConnectionLimitError as error:
        return (
            jsonify(error=str(error)),
            409,
            {"Cache-Control": "no-store"},
        )
    except Exception:
        app.logger.exception("MCP登録コマンドの発行に失敗しました。")
        return (
            jsonify(error="連携用コマンドの発行に失敗しました。時間をおいて再度お試しください。"),
            502,
            {"Cache-Control": "no-store"},
        )

    response = jsonify(**result)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/v1/claude-connect/exchange")
def api_claude_connect_exchange():
    """ペアリングコードを、実際のAPIトークンと引き換える（ログイン不要、コード自体が認証）。"""
    payload = _json_object()
    code = str(payload.get("code") or "").strip()
    if not code.isdigit() or len(code) != _CLAUDE_PAIRING_CODE_LENGTH:
        return jsonify(error="コードが正しくありません。"), 400, {"Cache-Control": "no-store"}

    try:
        result = exchange_pairing_code(code)
    except ClaudeConnectionLimitError as error:
        return jsonify(error=str(error)), 409, {"Cache-Control": "no-store"}
    except Exception:
        app.logger.exception("ペアリングコードの引き換えに失敗しました。")
        return (
            jsonify(error="引き換えに失敗しました。時間をおいて再度お試しください。"),
            502,
            {"Cache-Control": "no-store"},
        )

    if result is None:
        return (
            jsonify(error="コードが無効か、有効期限が切れています。もう一度発行してください。"),
            404,
            {"Cache-Control": "no-store"},
        )

    response = jsonify(**result)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/v1/claude-connect/status")
def api_claude_connect_status():
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error

    try:
        connected_at = get_claude_connect_status(uid)
        mcp_connected_at = get_claude_mcp_connected_at(uid)
        overview = get_claude_connect_overview(uid)
    except Exception:
        app.logger.exception("Claude連携状況の取得に失敗しました。")
        return jsonify(error="状況の取得に失敗しました。"), 502, {"Cache-Control": "no-store"}

    response = jsonify(
        connected=overview["connected"],
        connected_at=connected_at,
        mcp_connected_at=mcp_connected_at,
        connection_count=overview["connection_count"],
        max_connections=overview["max_connections"],
        disconnected=overview["disconnected"],
        remove_command=overview["remove_command"],
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/v1/claude-connect/revoke")
def api_claude_connect_revoke():
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error

    try:
        _revoke_user_tokens(uid)
    except Exception:
        app.logger.exception("Claude連携の解除に失敗しました。")
        return jsonify(error="連携の解除に失敗しました。"), 502, {"Cache-Control": "no-store"}

    response = jsonify(connected=False)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/v1/account/delete-data")
def api_account_delete_data():
    """アカウント削除のとき、usersドキュメント本体をサーバー側で消す。

    usersドキュメントには有料プランの状態・AIの利用回数・Claude連携の鍵が入るため、
    Firestoreのルールで画面側からは書き換え・削除できないようにしている。
    （画面側から消せると、利用回数の上限を消して何度でもAIを使えてしまう）
    Claude連携の鍵もここで失効させる（アカウントを消した後に鍵だけ生き残らないように）。
    有料プランが続いている場合は、請求が止まらないまま消えてしまうので先に解約してもらう。"""
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error

    try:
        user_data = _read_user_data(uid)
        subscription = user_data.get("subscription")
        if (
            isinstance(subscription, dict)
            and subscription.get("status") in _PRO_ACTIVE_STATUSES
            and not subscription.get("cancel_at_period_end")
        ):
            return (
                jsonify(error="有料プランが続いています。先にアカウント画面の「プランの管理」から解約してから、アカウントを削除してください。"),
                409,
                {"Cache-Control": "no-store"},
            )
        for connection in _load_claude_connections(user_data):
            _delete_connection_tokens(connection)
        get_firestore_client().collection("users").document(uid).delete()
    except Exception:
        app.logger.exception("アカウントのデータ削除に失敗しました。")
        return jsonify(error="アカウントのデータを削除できませんでした。時間をおいてもう一度お試しください。"), 502, {"Cache-Control": "no-store"}

    return jsonify(deleted=True), 200, {"Cache-Control": "no-store"}


# ── アプリ内のAIアシスタント（「AIに頼む」） ───────────────────────────────
# MCP経由でClaude Codeから頼んでいたこと（メモを開く・要約する・作る・直す・
# 移す・Todoを完了する）を、まとめときやの画面だけでできるようにする。
# 中身はMCPと同じrun_mcp_toolを呼ぶ。違いは次の3つ。
#   ・鍵付きメモは、Claude連携の設定に関係なく本文を読ませず、変更もさせない
#   ・「開く」「ゴミ箱へ移す」は画面側で行う（削除はいつもの確認画面を出す）
#   ・1人あたり1日の回数に上限を付ける（Gemini APIの費用を守るため）
_ASSISTANT_DAILY_LIMIT = int(os.getenv("ASSISTANT_DAILY_LIMIT", "50"))
# メモ生成より「名前からメモを探して道具を順に呼ぶ」力が要るので、別のモデルを使えるようにしておく。
_ASSISTANT_GEMINI_MODEL = os.getenv("ASSISTANT_GEMINI_MODEL", "gemini-3.5-flash-lite")
_ASSISTANT_MAX_STEPS = 8
_ASSISTANT_MAX_DELETES = 5
_ASSISTANT_MAX_HISTORY = 12
_ASSISTANT_MAX_MESSAGE_CHARS = 2000
_JST = timezone(timedelta(hours=9))

_ASSISTANT_SERVER_TOOL_NAMES = ["list_notes", "list_todos", "create_note", "update_note", "move_note", "complete_todo"]
_ASSISTANT_FIND_UNNEEDED_TOOL = {
    "name": "find_unneeded_notes",
    "description": (
        "消してもよさそうなメモ（本文が空・同じ内容の重複・チェック済みで放置・長く更新なし）を理由つきで探す。"
        "「いらないメモを探して」「整理したい」「片付けたい」と言われたときに使う。何も消さない。"
    ),
    "inputSchema": {"type": "object", "properties": {}},
}

_ASSISTANT_CLIENT_TOOLS = [
    {
        "name": "open_note",
        "description": "メモをアプリの画面で開いて表示する。「〇〇を開いて」「〇〇を見せて」と言われたときに使う。",
        "inputSchema": {
            "type": "object",
            "properties": {"note_id": {"type": "string", "description": "開くメモのID"}},
            "required": ["note_id"],
        },
    },
    {
        "name": "delete_note",
        "description": (
            "メモ（と子孫メモ）をゴミ箱へ移す。実行すると画面に確認が出て、利用者が「削除」を押した時だけ移る。"
            "ゴミ箱からは復元できる。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"note_id": {"type": "string", "description": "ゴミ箱へ移すメモのID"}},
            "required": ["note_id"],
        },
    },
]

_ASSISTANT_INSTRUCTIONS = """あなたは階層メモ帳アプリ「まとめときや」の中で動くアシスタントです。
利用者の頼みを、用意された道具（関数）を使って実行し、日本語で短く返事をします。

守ること:
- 利用者はメモをIDではなく名前で言う。まず list_notes を titles_only=true（必要なら query も）で呼んで対象のIDを特定する。
- 本文が必要なとき（要約・内容の質問など）は、list_notes に note_id を指定してそのメモだけ読む。全メモの本文をまとめて読まない。
- 「このメモ」「今開いているメモ」は、下に書いた「いま開いているメモ」のこと。
- 同じような名前のメモが複数あって決められないときは、実行せずに候補を挙げてどれか聞き返す。
- 「開いて」「見せて」は open_note を使う。要約や質問への答えは返事の文章で返し、頼まれない限りメモを書き換えない。
- 本文を書き換えるときは、元の本文を読んでから、残すべき内容を消さないように書く。画像のあるメモの本文は変更できない。
- 消すときは delete_note を使う（画面で利用者が確認してからゴミ箱へ移る）。完全削除はできない。
- 「いらないメモを探して」などと言われたら find_unneeded_notes を使い、候補を理由ごとにまとめて「題名（置き場所）：理由」の形で挙げる。
  多いときは理由ごとに件数と主なものだけ挙げる。候補は自動では消さず、どれを消すか利用者に聞く。
  利用者が消すものを指定したら、そのメモごとに delete_note を呼ぶ（1件ずつ画面で確認が出る）。
  「全部消して」と言われても一度に5件までにして、残りは次に回す。
- 鍵付きメモ（locked）の本文は読めず、変更もできない。そう伝えて回避策を探さない。
- 返事は短く、何をしたかが分かるように書く。メモのIDは返事に書かない。Markdownの記号（#や**）は使わない。
- メモ帳の操作と関係のない頼み（雑談・一般的な質問）にも短く答えてよいが、メモを勝手に作らない。"""


class AssistantLimitError(Exception):
    def __init__(self, limit: int | None = None):
        super().__init__(limit)
        self.limit = limit if limit is not None else _ASSISTANT_DAILY_LIMIT


def _assistant_function_declarations():
    tools = [tool for tool in _MCP_READ_TOOLS + _MCP_WRITE_TOOLS if tool["name"] in _ASSISTANT_SERVER_TOOL_NAMES]
    tools += [_ASSISTANT_FIND_UNNEEDED_TOOL] + _ASSISTANT_CLIENT_TOOLS
    return [
        genai_types.FunctionDeclaration(
            name=tool["name"],
            description=tool["description"],
            parameters_json_schema={k: v for k, v in tool["inputSchema"].items() if k != "additionalProperties"},
        )
        for tool in tools
    ]


def consume_assistant_quota(uid: str) -> int:
    """今日の利用回数を1増やし、残り回数を返す。上限を超えていればAssistantLimitError。"""
    from google.cloud import firestore as gcf

    db = get_firestore_client()
    ref = db.collection("users").document(uid)
    today = datetime.now(_JST).strftime("%Y-%m-%d")

    @gcf.transactional
    def bump(transaction):
        snap = ref.get(transaction=transaction)
        user_data = (snap.to_dict() or {}) if snap.exists else {}
        usage = user_data.get("ai_assistant_usage")
        count = usage.get("count", 0) if isinstance(usage, dict) and usage.get("date") == today else 0
        limit = assistant_daily_limit(uid, user_data)
        if count >= limit:
            raise AssistantLimitError(limit)
        transaction.set(ref, {"ai_assistant_usage": {"date": today, "count": count + 1}}, merge=True)
        return limit - count - 1

    return bump(db.transaction())


_AI_GENERATE_DAILY_LIMIT = int(os.getenv("AI_GENERATE_DAILY_LIMIT", "30"))


class GenerateLimitError(Exception):
    pass


def consume_generate_quota(uid: str) -> int:
    """AIメモ・AIマインドマップの今日の利用回数を1増やし、残りを返す。上限を超えていればAssistantLimitError。"""
    from google.cloud import firestore as gcf

    db = get_firestore_client()
    ref = db.collection("users").document(uid)
    today = datetime.now(_JST).strftime("%Y-%m-%d")

    @gcf.transactional
    def bump(transaction):
        snap = ref.get(transaction=transaction)
        user_data = (snap.to_dict() or {}) if snap.exists else {}
        usage = user_data.get("ai_generate_usage")
        count = usage.get("count", 0) if isinstance(usage, dict) and usage.get("date") == today else 0
        limit = ai_generate_daily_limit(uid, user_data)
        if count >= limit:
            raise GenerateLimitError(limit)
        transaction.set(ref, {"ai_generate_usage": {"date": today, "count": count + 1}}, merge=True)
        return limit - count - 1

    return bump(db.transaction())


def _consume_ai_generate_quota(uid: str):
    """今日の回数を1回使う。残っていなければ(レスポンス)を返す。
    入力の確認（空のテーマ・未対応のファイル）が済んでから呼ぶ。先に呼ぶと、
    入力ミスで400を返したときにも1回分減ってしまう。"""
    try:
        consume_generate_quota(uid)
    except GenerateLimitError as limit_error:
        limit = limit_error.args[0] if limit_error.args else _AI_GENERATE_DAILY_LIMIT
        message = f"AIメモ・AIマインドマップは1日{limit}回までです。明日また使えます。"
        if billing_enabled() and not is_pro_user(uid):
            message = f"無料プランのAIメモ・AIマインドマップは1日{limit}回までです。有料プラン（月{PRO_PRICE_YEN}円）なら1日{_AI_GENERATE_DAILY_LIMIT}回まで使えます。"
        return (
            jsonify(error=message),
            429,
            {"Cache-Control": "no-store"},
        )
    except Exception:
        app.logger.exception("AI生成の回数確認に失敗しました。")
        return jsonify(error="回数の確認に失敗しました。時間をおいて試してください。"), 503, {"Cache-Control": "no-store"}
    return None


# ── いらないメモの調査 ──
# 消してよさそうなメモを理由つきで挙げるだけ。消すかどうかは利用者が決める。
# 鍵付き・ピン留め・マインドマップと同期中・子メモを持つメモは候補にしない
# （子メモがあると、消したときに子まで一緒にゴミ箱へ入るため）。
_UNNEEDED_STALE_DAYS = 180
_UNNEEDED_DONE_DAYS = 30
_UNNEEDED_MAX_RESULTS = 60
_UNNEEDED_REASON_ORDER = {"empty": 0, "duplicate": 1, "done": 2, "stale": 3}


def _note_plain_text(content: str) -> str:
    text = re.sub(r"<[^>]+>", " ", str(content or ""))
    text = html_lib.unescape(text).replace("\u200b", "")
    return re.sub(r"\s+", " ", text).strip()


def _note_has_media(data: dict) -> bool:
    content = str(data.get("content") or "")
    return bool(data.get("media")) or "<img" in content or "<video" in content or bool(_INLINE_IMAGE_RE.search(content))


def _parse_iso(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def analyze_unneeded_notes(notes_by_id: dict[str, dict], now: datetime | None = None) -> dict:
    """notes_by_id は削除済みを除いた {id: Firestoreのデータ}。候補を理由の強い順に返す。"""
    now = now or datetime.now(timezone.utc)
    parents_with_children = {str(d.get("parent_id")) for d in notes_by_id.values() if d.get("parent_id")}
    candidates = []
    seen_content: dict[tuple[str, str], str] = {}

    ordered = sorted(notes_by_id.items(), key=lambda item: str(item[1].get("created_at") or ""))
    for note_id, data in ordered:
        if data.get("locked") or data.get("pinned") or data.get("linked_mindmap_id") or note_id in parents_with_children:
            continue
        title = str(data.get("title") or "").strip() or "無題"
        text = _note_plain_text(data.get("content"))
        has_media = _note_has_media(data)
        updated = _parse_iso(data.get("updated_at")) or _parse_iso(data.get("created_at"))
        days = (now - updated).days if updated else None

        reason = detail = None
        if not text and not has_media:
            reason, detail = "empty", "本文が空"
        elif text:
            key = (title, text)
            if key in seen_content:
                reason, detail = "duplicate", f"「{notes_by_id[seen_content[key]].get('title') or '無題'}」と題名・本文が同じ"
            else:
                seen_content[key] = note_id
        if reason is None and data.get("checked"):
            checked_at = _parse_iso(data.get("checked_at")) or updated
            if checked_at and (now - checked_at).days >= _UNNEEDED_DONE_DAYS:
                reason, detail = "done", f"チェック済みのまま{(now - checked_at).days}日"
        if reason is None and days is not None and days >= _UNNEEDED_STALE_DAYS:
            reason, detail = "stale", f"{days}日更新なし"
        if reason is None:
            continue
        candidates.append({
            "id": note_id,
            "title": title,
            "path": _ancestor_titles(note_id, notes_by_id),
            "reason": reason,
            "detail": detail,
            "preview": text[:80],
            "updated_at": updated.astimezone(_JST).strftime("%Y-%m-%d") if updated else "",
        })

    candidates.sort(key=lambda c: (_UNNEEDED_REASON_ORDER[c["reason"]], c["updated_at"]))
    return {
        "checked_count": len(notes_by_id),
        "candidate_count": len(candidates),
        "candidates": candidates[:_UNNEEDED_MAX_RESULTS],
        "rules": (
            f"empty=本文が空 / duplicate=題名と本文が同じメモが他にある / "
            f"done=チェック済みで{_UNNEEDED_DONE_DAYS}日以上 / stale={_UNNEEDED_STALE_DAYS}日以上更新なし。"
            "鍵付き・ピン留め・マップと同期中・子メモがあるメモは対象外"
        ),
    }


def find_unneeded_notes_for_uid(uid: str) -> dict:
    notes_by_id = {doc_id: data for doc_id, data in _user_note_documents(uid) if not data.get("deleted")}
    return analyze_unneeded_notes(notes_by_id)


def _assistant_note_is_locked(uid: str, note_id: str) -> bool:
    doc = _note_ref(uid, note_id).get()
    return bool(doc.exists and (doc.to_dict() or {}).get("locked"))


def run_assistant_tool(uid: str, name: str, arguments: dict, actions: list) -> str:
    """AIが呼んだ道具を1つ実行して、AIへ返す文字列を作る。画面で行うものはactionsへ積む。"""
    if name in ("open_note", "delete_note"):
        note_id = _mcp_note_id_arg(arguments)
        doc = _note_ref(uid, note_id).get()
        data = (doc.to_dict() or {}) if doc.exists else {}
        if not doc.exists or data.get("deleted"):
            raise McpToolError("指定されたメモが見つかりません。")
        if name == "delete_note" and data.get("locked"):
            raise McpToolError("鍵付きメモはAIからは消せません。")
        if name == "delete_note" and sum(1 for a in actions if a["type"] == "delete_note") >= _ASSISTANT_MAX_DELETES:
            raise McpToolError(f"一度に消せるのは{_ASSISTANT_MAX_DELETES}件までです。残りは次の頼みで指定してください。")
        actions.append({"type": name, "note_id": note_id, "title": data.get("title") or "無題"})
        if name == "open_note":
            return json.dumps({"opened": True, "title": data.get("title")}, ensure_ascii=False)
        return json.dumps(
            {"status": "画面に削除の確認を出した。利用者が押すまでゴミ箱へは移っていない。"},
            ensure_ascii=False,
        )

    if name == "find_unneeded_notes":
        return json.dumps(find_unneeded_notes_for_uid(uid), ensure_ascii=False)

    if name not in _ASSISTANT_SERVER_TOOL_NAMES:
        raise McpToolError(f"未知のツールです: {name}")

    if name == "list_notes":
        notes = subtree_notes_for_mcp(uid, arguments or {}, include_locked=False)
        if notes is None:
            notes = fetch_all_notes_for_uid(uid, include_locked=False)
        notes = filter_notes_for_mcp(notes, arguments or {})
        return json.dumps({"count": len(notes), "notes": notes}, ensure_ascii=False)

    if name == "list_todos":
        # 鍵付きメモの本文は、Claude連携の設定に関係なくAIへ渡さない。
        project = str((arguments or {}).get("project") or "").strip() or None
        todos = fetch_incomplete_todos_for_uid(uid, project, include_locked=False)
        return json.dumps({"count": len(todos), "todos": todos}, ensure_ascii=False)

    if name in ("update_note", "move_note"):
        note_id = _mcp_note_id_arg(arguments)
        if _assistant_note_is_locked(uid, note_id):
            raise McpToolError("鍵付きメモはAIからは変更できません。")

    if name == "create_note" and note_limit_reached(uid):
        raise McpToolError(NOTE_LIMIT_MESSAGE)

    result = run_mcp_tool(uid, True, name, arguments or {})
    if name in ("create_note", "update_note", "move_note", "complete_todo"):
        actions.append({"type": "reload"})
    return result


def _assistant_history_contents(history) -> list:
    contents = []
    if not isinstance(history, list):
        return contents
    for item in history[-_ASSISTANT_MAX_HISTORY:]:
        if not isinstance(item, dict):
            continue
        role = "model" if item.get("role") == "assistant" else "user"
        text = str(item.get("text") or "").strip()[:_ASSISTANT_MAX_MESSAGE_CHARS]
        if text:
            contents.append(genai_types.Content(role=role, parts=[genai_types.Part.from_text(text=text)]))
    return contents


def _run_assistant_loop(client, model, system_instruction, declarations, history, message, execute) -> tuple[str, list]:
    """Geminiに道具を呼ばせながら、最大_ASSISTANT_MAX_STEPS往復で返事を作る。
    execute(name, arguments, actions) が道具1つを実行し、AIへ返す文字列を返す。"""
    now = datetime.now(_JST).strftime("%Y-%m-%d %H:%M")
    config = genai_types.GenerateContentConfig(
        system_instruction=f"{system_instruction}\n現在の日時（日本時間）: {now}",
        tools=[genai_types.Tool(function_declarations=declarations)],
        automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(disable=True),
        temperature=0.3,
        max_output_tokens=2048,
    )
    contents = _assistant_history_contents(history)
    contents.append(genai_types.Content(role="user", parts=[genai_types.Part.from_text(text=message)]))

    actions: list = []
    reply = ""
    for _ in range(_ASSISTANT_MAX_STEPS):
        response = client.models.generate_content(model=model or _ASSISTANT_GEMINI_MODEL, contents=contents, config=config)
        calls = response.function_calls or []
        if not calls:
            reply = (response.text or "").strip()
            break
        contents.append(response.candidates[0].content)
        parts = []
        for call in calls:
            arguments = dict(call.args or {})
            try:
                result = {"result": execute(call.name, arguments, actions)}
            except McpToolError as error:
                result = {"error": str(error)}
            except Exception:
                app.logger.exception("AIアシスタントの道具の実行に失敗しました。")
                result = {"error": "処理に失敗しました。"}
            parts.append(genai_types.Part.from_function_response(name=call.name, response=result))
        contents.append(genai_types.Content(role="user", parts=parts))
    else:
        reply = "手順が多すぎて最後までできませんでした。頼みごとを小さく分けてもう一度お願いします。"
    return reply or "うまく返事を作れませんでした。言い方を変えてもう一度お願いします。", actions


def run_assistant(uid: str, message: str, history, current_note: dict | None, client=None, model: str | None = None) -> dict:
    """メモ画面の頼み1回ぶん。"""
    current = "なし"
    if current_note and current_note.get("id"):
        current = f"「{str(current_note.get('title') or '無題')[:120]}」（ID: {str(current_note['id'])[:200]}）"
    reply, actions = _run_assistant_loop(
        client or create_gemini_client(),
        model,
        f"{_ASSISTANT_INSTRUCTIONS}\n\nいま開いているメモ: {current}",
        _assistant_function_declarations(),
        history,
        message,
        lambda name, arguments, acts: run_assistant_tool(uid, name, arguments, acts),
    )
    # reloadは1回で足りる
    deduped = []
    for action in actions:
        if action["type"] == "reload" and any(a["type"] == "reload" for a in deduped):
            continue
        deduped.append(action)
    return {"reply": reply, "actions": deduped}


# ── マインドマップ画面の「AIに頼む」 ──
# マインドマップは配置の計算・メモとの同期・「戻す」を画面側で持っているので、
# サーバーは書き換えず、AIが決めた操作を画面へ返すだけにする。
# 開いているマップの中身と、マップの一覧は画面から送ってもらう。
_MINDMAP_ASSISTANT_MAX_NODES = 600
_MINDMAP_ASSISTANT_MAX_MAPS = 300
_MINDMAP_ASSISTANT_MAX_MEMO = 400

_MINDMAP_ASSISTANT_TOOLS = [
    {
        "name": "open_map",
        "description": "別のマインドマップを開く。「〇〇のマップを開いて」と言われたときに使う。",
        "inputSchema": {
            "type": "object",
            "properties": {"map_id": {"type": "string", "description": "開くマップのID（マップ一覧のid）"}},
            "required": ["map_id"],
        },
    },
    {
        "name": "select_node",
        "description": "開いているマップのノードを選んで表示する。「〇〇はどこ」「〇〇を選んで」と言われたときに使う。",
        "inputSchema": {
            "type": "object",
            "properties": {"node_id": {"type": "string"}},
            "required": ["node_id"],
        },
    },
    {
        "name": "add_nodes",
        "description": (
            "開いているマップで、parent_node_idのノードの下に子ノードを追加する。"
            "nodesの各要素は {title, children}。childrenは孫ノードの題名の配列（省略可）。"
            "「〇〇の下に△△を足して」「〇〇を広げて／アイデアを出して」と言われたときに使う。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "parent_node_id": {"type": "string", "description": "親にするノードのID"},
                "nodes": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "ノードの題名（短く）"},
                            "children": {"type": "array", "items": {"type": "string"}, "description": "その下に付ける孫ノードの題名"},
                        },
                        "required": ["title"],
                    },
                },
            },
            "required": ["parent_node_id", "nodes"],
        },
    },
    {
        "name": "rename_node",
        "description": "ノードの題名を変える。",
        "inputSchema": {
            "type": "object",
            "properties": {"node_id": {"type": "string"}, "title": {"type": "string"}},
            "required": ["node_id", "title"],
        },
    },
    {
        "name": "set_node_memo",
        "description": (
            "ノードに付けるメモ（補足の文章）を変える。「追記」「書き足す」はappend=trueにして足す文だけを渡す"
            "（元のメモは残る）。append=falseはメモ全体の置き換えで、空文字なら消す。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {"type": "string"},
                "memo": {"type": "string", "description": "append=trueなら足す文、falseなら新しいメモ全体"},
                "append": {"type": "boolean", "description": "trueなら元のメモの後ろに足す"},
            },
            "required": ["node_id", "memo", "append"],
        },
    },
    {
        "name": "delete_node",
        "description": "ノードとその子ノードを消す。画面に確認が出て、利用者が押したときだけ消える。中心テーマは消せない。",
        "inputSchema": {
            "type": "object",
            "properties": {"node_id": {"type": "string"}},
            "required": ["node_id"],
        },
    },
]

_MINDMAP_ASSISTANT_INSTRUCTIONS = """あなたは階層メモ帳アプリ「まとめときや」のマインドマップ画面で動くアシスタントです。
利用者の頼みを、用意された道具（関数）を使って実行し、日本語で短く返事をします。

守ること:
- 開いているマップのノード一覧と、マップの一覧を下に載せている。ノードやマップはIDではなく名前で言われるので、一覧からIDを探して道具に渡す。
- 「このマップ」「今のマップ」は開いているマップ。「このノード」「選んでいるノード」は選択中のノード。
- 要約・内容の質問には、ノード一覧を読んで返事の文章で答える。頼まれない限りマップを書き換えない。
- ノードを足すときは、題名を短く（15文字くらいまで）する。既にある題名と同じものは足さない。
- 同じような名前が複数あって決められないときは、実行せずに候補を挙げてどれか聞き返す。
- 消すときは delete_node を使う（画面で利用者が確認してから消える）。
- 返事は短く、何をしたかが分かるように書く。IDは返事に書かない。Markdownの記号（#や**）は使わない。"""


def _clip(value, limit: int) -> str:
    return str(value or "")[:limit]


def _mindmap_context(raw) -> dict:
    """画面から届いたマインドマップ情報を、大きさを絞って整える。"""
    raw = raw if isinstance(raw, dict) else {}
    current = raw.get("current") if isinstance(raw.get("current"), dict) else None
    maps = [
        {"id": _clip(m.get("id"), 200), "title": _clip(m.get("title"), 80) or "無題"}
        for m in (raw.get("maps") or [])[:_MINDMAP_ASSISTANT_MAX_MAPS]
        if isinstance(m, dict) and m.get("id")
    ]
    out = {"maps": maps, "current": None}
    if current and current.get("id"):
        nodes = [
            {
                "id": _clip(n.get("id"), 200),
                "parent_id": _clip(n.get("parent_id"), 200) or None,
                "title": _clip(n.get("title"), 80),
                "memo": _clip(n.get("memo"), _MINDMAP_ASSISTANT_MAX_MEMO),
            }
            for n in (current.get("nodes") or [])[:_MINDMAP_ASSISTANT_MAX_NODES]
            if isinstance(n, dict) and n.get("id")
        ]
        out["current"] = {
            "id": _clip(current.get("id"), 200),
            "title": _clip(current.get("title"), 80) or "無題",
            "selected_node_id": _clip(current.get("selected_node_id"), 200) or None,
            "read_only": bool(current.get("read_only")),
            "nodes": nodes,
        }
    return out


def run_mindmap_assistant_tool(context: dict, name: str, arguments: dict, actions: list) -> str:
    current = context.get("current")
    node_ids = {n["id"] for n in current["nodes"]} if current else set()

    if name == "open_map":
        map_id = str(arguments.get("map_id") or "")
        title = next((m["title"] for m in context["maps"] if m["id"] == map_id), None)
        if title is None:
            raise McpToolError("指定されたマップが見つかりません。")
        actions.append({"type": "open_map", "map_id": map_id, "title": title})
        return json.dumps({"opened": True, "title": title}, ensure_ascii=False)

    if name not in {tool["name"] for tool in _MINDMAP_ASSISTANT_TOOLS}:
        raise McpToolError(f"未知のツールです: {name}")
    if not current:
        raise McpToolError("マインドマップが開かれていません。")
    if name != "select_node" and current.get("read_only"):
        raise McpToolError("このマップは今は編集できません（発表モードか閲覧専用です）。")

    def node_arg(key="node_id"):
        node_id = str(arguments.get(key) or "")
        if node_id not in node_ids:
            raise McpToolError("指定されたノードが見つかりません。")
        return node_id

    if name == "select_node":
        actions.append({"type": "select_node", "node_id": node_arg()})
        return json.dumps({"selected": True})

    if name == "add_nodes":
        parent_id = node_arg("parent_node_id")
        items = []
        for item in (arguments.get("nodes") or [])[:30]:
            if isinstance(item, str):
                item = {"title": item}
            if not isinstance(item, dict):
                continue
            title = _clip(item.get("title"), 80).strip()
            if not title:
                continue
            children = [_clip(c, 80).strip() for c in (item.get("children") or [])[:20] if isinstance(c, str) and c.strip()]
            items.append({"title": title, "children": children})
        if not items:
            raise McpToolError("追加するノードの題名を指定してください。")
        actions.append({"type": "add_nodes", "parent_node_id": parent_id, "nodes": items})
        return json.dumps({"status": "画面で追加した", "count": len(items)}, ensure_ascii=False)

    if name == "rename_node":
        node_id = node_arg()
        title = _clip(arguments.get("title"), 80).strip()
        if not title:
            raise McpToolError("新しい題名を指定してください。")
        actions.append({"type": "rename_node", "node_id": node_id, "title": title})
        return json.dumps({"status": "画面で変更した"}, ensure_ascii=False)

    if name == "set_node_memo":
        node_id = node_arg()
        actions.append({
            "type": "set_node_memo",
            "node_id": node_id,
            "memo": _clip(arguments.get("memo"), 5000),
            "append": bool(arguments.get("append")),
        })
        return json.dumps({"status": "画面で変更した"}, ensure_ascii=False)

    if name == "delete_node":
        node_id = node_arg()
        node = next(n for n in current["nodes"] if n["id"] == node_id)
        roots = [n for n in current["nodes"] if not n["parent_id"]]
        if not node["parent_id"] and len(roots) <= 1:
            raise McpToolError("中心テーマは消せません。")
        actions.append({"type": "delete_node", "node_id": node_id, "title": node["title"]})
        return json.dumps({"status": "画面に削除の確認を出した。利用者が押すまで消えていない。"}, ensure_ascii=False)

    raise McpToolError(f"未知のツールです: {name}")


def run_mindmap_assistant(message: str, history, mindmap, client=None, model: str | None = None) -> dict:
    """マインドマップ画面の頼み1回ぶん。"""
    context = _mindmap_context(mindmap)
    current = context["current"]
    if current:
        selected = next((n for n in current["nodes"] if n["id"] == current["selected_node_id"]), None)
        state_text = (
            f"開いているマップ: 「{current['title']}」\n"
            f"選択中のノード: {('「' + selected['title'] + '」（ID: ' + selected['id'] + '）') if selected else 'なし'}\n"
            f"ノード一覧（JSON）: {json.dumps(current['nodes'], ensure_ascii=False)}"
        )
    else:
        state_text = "開いているマップ: なし"
    state_text += f"\nマップの一覧（JSON）: {json.dumps(context['maps'], ensure_ascii=False)}"
    declarations = [
        genai_types.FunctionDeclaration(name=t["name"], description=t["description"], parameters_json_schema=t["inputSchema"])
        for t in _MINDMAP_ASSISTANT_TOOLS
    ]
    reply, actions = _run_assistant_loop(
        client or create_gemini_client(),
        model,
        f"{_MINDMAP_ASSISTANT_INSTRUCTIONS}\n\n{state_text}",
        declarations,
        history,
        message,
        lambda name, arguments, acts: run_mindmap_assistant_tool(context, name, arguments, acts),
    )
    return {"reply": reply, "actions": actions}


@app.post("/api/v1/assistant")
def api_assistant():
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error

    payload = _json_object()
    message = str(payload.get("message") or "").strip()
    if not message:
        return jsonify(error="頼みたいことを入力してください。"), 400, {"Cache-Control": "no-store"}
    if len(message) > _ASSISTANT_MAX_MESSAGE_CHARS:
        return jsonify(error=f"{_ASSISTANT_MAX_MESSAGE_CHARS}文字以内で入力してください。"), 400, {"Cache-Control": "no-store"}
    current_note = payload.get("current_note") if isinstance(payload.get("current_note"), dict) else None

    try:
        remaining = consume_assistant_quota(uid)
    except AssistantLimitError as limit_error:
        message_text = f"今日はAIに頼める回数（{limit_error.limit}回）を使い切りました。明日また使えます。"
        if billing_enabled() and not is_pro_user(uid):
            message_text += "有料プランにすると、もっと多く使えます。"
        return jsonify(error=message_text, upgrade=billing_enabled()), 429, {"Cache-Control": "no-store"}
    except Exception:
        app.logger.exception("AIアシスタントの回数記録に失敗しました。")
        return jsonify(error="処理に失敗しました。時間をおいて試してください。"), 502, {"Cache-Control": "no-store"}

    try:
        if payload.get("mode") == "mindmap":
            result = run_mindmap_assistant(message, payload.get("history"), payload.get("mindmap"))
        else:
            result = run_assistant(uid, message, payload.get("history"), current_note)
    except Exception:
        app.logger.exception("AIアシスタントの応答に失敗しました。")
        return jsonify(error="AIの応答に失敗しました。時間をおいて試してください。"), 502, {"Cache-Control": "no-store"}

    response = jsonify(reply=result["reply"], actions=result["actions"], remaining=remaining)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/ai-note")
def api_ai_note():
    uid, auth_error = verify_firebase_id_token()
    if auth_error:
        return auth_error
    try:
        prompt, image_part = get_ai_input_from_request()
    except ValueError as e:
        return jsonify(error=str(e)), 400
    denied = _consume_ai_generate_quota(uid)
    if denied:
        return denied

    try:
        client = create_gemini_client()
        response = client.models.generate_content(
            model=_GEMINI_MODEL,
            contents=build_ai_contents(_NOTE_PROMPT, prompt, image_part),
            config=genai_types.GenerateContentConfig(
                response_mime_type="application/json",
                max_output_tokens=4096,
                temperature=0.7,
            ),
        )
        raw = response.text.strip()
        if raw.startswith("```"):
            lines = raw.splitlines()
            raw = "\n".join(lines[1:-1] if lines[-1].startswith("```") else lines[1:])
        tree = json.loads(raw)
    except Exception:
        app.logger.exception("AI生成に失敗しました。")
        return jsonify(error="AIの生成に失敗しました。時間をおいて試してください。"), 502

    return jsonify(tree=tree)


@app.post("/api/ai-mindmap")
def api_ai_mindmap():
    uid, auth_error = verify_firebase_id_token()
    if auth_error:
        return auth_error
    try:
        prompt, image_part = get_ai_input_from_request()
    except ValueError as e:
        return jsonify(error=str(e)), 400
    denied = _consume_ai_generate_quota(uid)
    if denied:
        return denied

    try:
        client = create_gemini_client()
        response = client.models.generate_content(
            model=_GEMINI_MODEL,
            contents=build_ai_contents(_MINDMAP_PROMPT, prompt, image_part),
            config=genai_types.GenerateContentConfig(
                response_mime_type="application/json",
                max_output_tokens=4096,
                temperature=0.7,
            ),
        )
        raw = response.text.strip()
        if raw.startswith("```"):
            lines = raw.splitlines()
            raw = "\n".join(lines[1:-1] if lines[-1].startswith("```") else lines[1:])
        tree = normalize_ai_mindmap_tree(json.loads(raw))
    except Exception:
        app.logger.exception("AI生成に失敗しました。")
        return jsonify(error="AIの生成に失敗しました。時間をおいて試してください。"), 502

    return jsonify(tree=tree)


# ── 有料プラン（Stripe） ───────────────────────────────────────────────
# 月300円のプラン。有料会員にするのは次の2つ。
#   ・AIに頼める回数を増やす（無料は少なめ、有料は多め）
#   ・Claude連携を使えるようにする（2026-12-08決定：前から連携していた人も有料。
#     PRO_LAUNCH_AT は設定しない。設定すると、その日時より前に連携した人が無料のままになる）
# Stripeの設定（STRIPE_SECRET_KEY・STRIPE_PRICE_ID・STRIPE_WEBHOOK_SECRET）が
# 3つそろうまでは「課金なし」の動きのまま。つまり、設定を入れない限り今までと変わらない。
# カード番号はこちらでは扱わない（Stripeの画面で入力される）。
PRO_PRICE_YEN = 300
# 2026-12-10 決定：無料でできることを「試せる量」に絞る（判断記録/20261210_有料プランの中身を広げる.md）。
# サーバーで確実に止めるのは AI・AIで作る回数・AIが作るメモの数・Claude連携。
# メモ／マップ／クイックメモの数、同期、共同編集の開始、画像、履歴、テンプレート保存、紙の色は画面側で止める。
_ASSISTANT_FREE_DAILY_LIMIT = int(os.getenv("ASSISTANT_FREE_DAILY_LIMIT", "3"))
FREE_AI_GENERATE_DAILY_LIMIT = int(os.getenv("FREE_AI_GENERATE_DAILY_LIMIT", "1"))
FREE_NOTE_LIMIT = int(os.getenv("FREE_NOTE_LIMIT", "100"))
FREE_MINDMAP_LIMIT = int(os.getenv("FREE_MINDMAP_LIMIT", "1"))
FREE_QUICK_MEMO_LIMIT = int(os.getenv("FREE_QUICK_MEMO_LIMIT", "5"))
FREE_HISTORY_DAYS = int(os.getenv("FREE_HISTORY_DAYS", "3"))
_ASSISTANT_PRO_DAILY_LIMIT = int(os.getenv("ASSISTANT_PRO_DAILY_LIMIT", "100"))
_PRO_ACTIVE_STATUSES = {"active", "trialing"}
CLAUDE_PLAN_REQUIRED_MESSAGE = "Claude連携は有料プラン（月300円）で使えます。アカウント画面から有料プランにできます。"


def billing_enabled() -> bool:
    return all(os.getenv(name, "").strip() for name in ("STRIPE_SECRET_KEY", "STRIPE_PRICE_ID", "STRIPE_WEBHOOK_SECRET"))


def _is_operator_uid(uid: str) -> bool:
    """運営者（ゆーしん）のuid。いつでも有料と同じ扱い。"""
    operators = {
        os.getenv("CLAUDE_AGENT_OWNER_UID", "").strip(),
        os.getenv(_TODO_API_UID_ENV, "").strip(),
    }
    return bool(uid) and uid in operators


def _to_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    return None


def is_pro_user(uid: str, user_data: dict | None = None) -> bool:
    """有料会員か。運営者、または契約が有効（支払い済みの期間内）なら True。"""
    if _is_operator_uid(uid):
        return True
    if user_data is None:
        user_data = _read_user_data(uid)
    subscription = user_data.get("subscription")
    if not isinstance(subscription, dict) or subscription.get("status") not in _PRO_ACTIVE_STATUSES:
        return False
    period_end = _to_datetime(subscription.get("current_period_end"))
    return period_end is None or period_end > datetime.now(timezone.utc)


def assistant_daily_limit(uid: str, user_data: dict | None = None) -> int:
    if not billing_enabled():
        return _ASSISTANT_DAILY_LIMIT
    return _ASSISTANT_PRO_DAILY_LIMIT if is_pro_user(uid, user_data) else _ASSISTANT_FREE_DAILY_LIMIT


def ai_generate_daily_limit(uid: str, user_data: dict | None = None) -> int:
    """AIメモ・AIマインドマップの1日の上限。課金の設定が無いうちは今まで通り。"""
    if not billing_enabled() or is_pro_user(uid, user_data):
        return _AI_GENERATE_DAILY_LIMIT
    return FREE_AI_GENERATE_DAILY_LIMIT


def free_plan_limits() -> dict:
    """無料プランの上限（画面側で使う）。"""
    return {
        "notes": FREE_NOTE_LIMIT,
        "mindmaps": FREE_MINDMAP_LIMIT,
        "quick_memos": FREE_QUICK_MEMO_LIMIT,
        "history_days": FREE_HISTORY_DAYS,
        "ai_assistant": _ASSISTANT_FREE_DAILY_LIMIT,
        "ai_generate": FREE_AI_GENERATE_DAILY_LIMIT,
    }


def count_active_notes(uid: str, stop_at: int | None = None) -> int:
    """ゴミ箱に入っていないメモの数。stop_at まで数えたら打ち切る。"""
    count = 0
    for doc in get_firestore_client().collection("users").document(uid).collection("notes").select(["deleted"]).stream():
        if (doc.to_dict() or {}).get("deleted"):
            continue
        count += 1
        if stop_at is not None and count >= stop_at:
            break
    return count


def note_limit_reached(uid: str) -> bool:
    """無料プランでメモの上限に達しているか。課金の設定が無いうち・有料会員は常にFalse。"""
    if not billing_enabled() or is_pro_user(uid):
        return False
    return count_active_notes(uid, stop_at=FREE_NOTE_LIMIT) >= FREE_NOTE_LIMIT


NOTE_LIMIT_MESSAGE = f"無料プランのメモは{FREE_NOTE_LIMIT}件までです。有料プラン（月{PRO_PRICE_YEN}円）なら無制限に作れます。"


def _earliest_claude_connection(user_data: dict) -> datetime | None:
    created = [_to_datetime(c.get("created_at")) for c in _load_claude_connections(user_data)]
    created = [c for c in created if c]
    legacy = _to_datetime(user_data.get("claude_connected_at"))
    if legacy:
        created.append(legacy)
    return min(created) if created else None


def claude_connect_allowed(uid: str) -> bool:
    """Claude連携を使ってよいか。課金の設定が無いうちは誰でもよい。
    課金を始めたあとは、有料会員か、課金開始（PRO_LAUNCH_AT）より前に連携していた人だけ。"""
    if not billing_enabled() or _is_operator_uid(uid):
        return True
    user_data = _read_user_data(uid)
    if is_pro_user(uid, user_data):
        return True
    launch_at = _to_datetime(_parse_iso_datetime(os.getenv("PRO_LAUNCH_AT", "")))
    first = _earliest_claude_connection(user_data)
    return bool(launch_at and first and first < launch_at)


def _parse_iso_datetime(text: str) -> datetime | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _stripe():
    import stripe

    stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "").strip()
    return stripe


def _subscription_period_end(subscription) -> int | None:
    end = subscription.get("current_period_end")
    if end:
        return end
    items = (subscription.get("items") or {}).get("data") or []
    return items[0].get("current_period_end") if items else None


def save_subscription(uid: str, subscription) -> None:
    """Stripeの契約の状態を、利用者のデータに写す。"""
    end = _subscription_period_end(subscription)
    get_firestore_client().collection("users").document(uid).set(
        {
            "subscription": {
                "status": subscription.get("status"),
                "current_period_end": _to_datetime(end),
                "cancel_at_period_end": bool(subscription.get("cancel_at_period_end")),
                "stripe_customer_id": subscription.get("customer"),
                "stripe_subscription_id": subscription.get("id"),
                "updated_at": datetime.now(timezone.utc),
            }
        },
        merge=True,
    )


def _billing_unavailable():
    return jsonify(error="有料プランは準備中です。"), 503, {"Cache-Control": "no-store"}


@app.get("/api/v1/billing/status")
def api_billing_status():
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error
    user_data = _read_user_data(uid)
    subscription = user_data.get("subscription") if isinstance(user_data.get("subscription"), dict) else {}
    period_end = _to_datetime(subscription.get("current_period_end"))
    response = jsonify(
        enabled=billing_enabled(),
        plan="pro" if is_pro_user(uid, user_data) else "free",
        operator=_is_operator_uid(uid),
        cancel_at_period_end=bool(subscription.get("cancel_at_period_end")),
        current_period_end=period_end.isoformat() if period_end else None,
        has_customer=bool(subscription.get("stripe_customer_id")),
        price_yen=PRO_PRICE_YEN,
        free_ai_limit=_ASSISTANT_FREE_DAILY_LIMIT,
        pro_ai_limit=_ASSISTANT_PRO_DAILY_LIMIT,
        free_limits=free_plan_limits(),
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/v1/billing/checkout")
def api_billing_checkout():
    """Stripeの支払い画面へ進むURLを返す。"""
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error
    if not billing_enabled():
        return _billing_unavailable()
    user_data = _read_user_data(uid)
    if is_pro_user(uid, user_data):
        return jsonify(error="すでに有料プランです。"), 409, {"Cache-Control": "no-store"}
    subscription = user_data.get("subscription") if isinstance(user_data.get("subscription"), dict) else {}
    params = {
        "mode": "subscription",
        "line_items": [{"price": os.getenv("STRIPE_PRICE_ID", "").strip(), "quantity": 1}],
        "client_reference_id": uid,
        "subscription_data": {"metadata": {"uid": uid}},
        "success_url": f"{SITE_URL}/app?billing=success",
        "cancel_url": f"{SITE_URL}/app?billing=cancel",
        "locale": "ja",
    }
    if subscription.get("stripe_customer_id"):
        params["customer"] = subscription["stripe_customer_id"]
    try:
        session = _stripe().checkout.Session.create(**params)
    except Exception:
        app.logger.exception("Stripeの支払い画面の作成に失敗しました。")
        return jsonify(error="支払い画面を開けませんでした。時間をおいて試してください。"), 502, {"Cache-Control": "no-store"}
    return jsonify(url=session["url"]), 200, {"Cache-Control": "no-store"}


@app.post("/api/v1/billing/portal")
def api_billing_portal():
    """解約・支払い方法の変更をするStripeの管理画面へ進むURLを返す。"""
    uid, auth_error = verify_firebase_id_token()
    if auth_error is not None:
        return auth_error
    if not billing_enabled():
        return _billing_unavailable()
    subscription = _read_user_data(uid).get("subscription")
    customer = subscription.get("stripe_customer_id") if isinstance(subscription, dict) else None
    if not customer:
        return jsonify(error="契約が見つかりません。"), 404, {"Cache-Control": "no-store"}
    try:
        session = _stripe().billing_portal.Session.create(customer=customer, return_url=f"{SITE_URL}/app")
    except Exception:
        app.logger.exception("Stripeの管理画面の作成に失敗しました。")
        return jsonify(error="管理画面を開けませんでした。時間をおいて試してください。"), 502, {"Cache-Control": "no-store"}
    return jsonify(url=session["url"]), 200, {"Cache-Control": "no-store"}


@app.post("/api/v1/billing/webhook")
def api_billing_webhook():
    """Stripeからの通知。署名が合うものだけを受け付ける。"""
    if not billing_enabled():
        return _billing_unavailable()
    try:
        event = _stripe().Webhook.construct_event(
            request.get_data(),
            request.headers.get("Stripe-Signature", ""),
            os.getenv("STRIPE_WEBHOOK_SECRET", "").strip(),
        )
    except Exception:
        return jsonify(error="署名を確認できませんでした。"), 400, {"Cache-Control": "no-store"}

    # 新しいstripeライブラリのデータは辞書そのものではない（.get()が使えない）ので辞書に直す
    event = event.to_dict() if hasattr(event, "to_dict") else event
    kind = event["type"]
    obj = event["data"]["object"]
    try:
        if kind == "checkout.session.completed" and obj.get("mode") == "subscription":
            uid = obj.get("client_reference_id")
            if uid and obj.get("subscription"):
                retrieved = _stripe().Subscription.retrieve(obj["subscription"])
                save_subscription(uid, retrieved.to_dict() if hasattr(retrieved, "to_dict") else retrieved)
        elif kind in ("customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted"):
            uid = (obj.get("metadata") or {}).get("uid")
            if uid:
                # Stripeの通知は届く順番が保証されない。通知に入っている（古いかもしれない）
                # 状態ではなく、いまの最新の状態を取り直して保存する。
                latest = _stripe().Subscription.retrieve(obj["id"])
                save_subscription(uid, latest.to_dict() if hasattr(latest, "to_dict") else latest)
    except Exception:
        # Stripeは失敗すると送り直してくれる
        app.logger.exception("Stripeの通知の処理に失敗しました。")
        return jsonify(error="処理に失敗しました。"), 500, {"Cache-Control": "no-store"}
    return jsonify(received=True), 200, {"Cache-Control": "no-store"}


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5006"))
    app.run(debug=True, port=port)
