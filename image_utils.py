"""
画像検証・処理モジュール
電子帳簿保存法の要件に基づく画像品質チェック
"""

import hashlib
import os
from datetime import datetime
from pathlib import Path
from typing import Dict, Tuple, Optional
from PIL import Image, ExifTags
import io

# 最小DPI要件
MIN_DPI = 200

# A6サイズの標準サイズ（mm）
A6_WIDTH_MM = 105
A6_HEIGHT_MM = 148

# 1インチ = 25.4mm
MM_PER_INCH = 25.4


def get_dpi_from_dimensions(width_px: int, height_px: int) -> int:
    """
    ピクセルサイズからDPIを推定（A6サイズと仮定）

    Args:
        width_px: 画像幅（ピクセル）
        height_px: 画像高さ（ピクセル）

    Returns:
        推定DPI値
    """
    # A6の標準サイズを想定して逆算
    dpi_width = (width_px / A6_WIDTH_MM) * MM_PER_INCH
    dpi_height = (height_px / A6_HEIGHT_MM) * MM_PER_INCH

    # 平均を取る
    return int((dpi_width + dpi_height) / 2)


def validate_image(uploaded_file) -> Dict:
    """
    アップロードされた画像をバリデーション

    Args:
        uploaded_file: Streamlitのアップロードファイルオブジェクト

    Returns:
        バリデーション結果の辞書:
        {
            'is_valid': bool,
            'dpi': int,
            'color_mode': str,
            'width': int,
            'height': int,
            'file_size': int,
            'errors': List[str],
            'warnings': List[str]
        }
    """
    errors = []
    warnings = []

    try:
        # 画像を開く
        image = Image.open(uploaded_file)
        image.load()  # 画像データを完全にロード

        width, height = image.size
        color_mode = image.mode
        file_size = uploaded_file.size if hasattr(uploaded_file, 'size') else len(uploaded_file.getvalue())

        # DPIを取得（EXIFデータから）
        exif_dpi = None
        if hasattr(image, 'info') and 'dpi' in image.info:
            dpi_tuple = image.info['dpi']
            exif_dpi = int(dpi_tuple[0]) if dpi_tuple else None

        # ピクセル寸法からの推定DPI（レシート＝A6サイズ想定）
        estimated_dpi = get_dpi_from_dimensions(width, height)

        # 判定: EXIF DPIが200以上ならそのまま採用
        # EXIF DPIが低くても（スマホは72dpi等）、ピクセル数が十分なら推定DPIを採用
        if exif_dpi and exif_dpi >= MIN_DPI:
            dpi = exif_dpi
        elif estimated_dpi >= MIN_DPI:
            dpi = estimated_dpi
            warnings.append(f"EXIF DPIは{exif_dpi or '不明'}ですが、画素数から実質{estimated_dpi}dpi相当と判定しました")
        else:
            dpi = exif_dpi or estimated_dpi

        # 画像形式チェック
        if image.format not in ['JPEG', 'JPG', 'PNG']:
            errors.append(f"非対応画像形式です: {image.format}")

        # DPIチェック（200dpi以上が要件）
        if dpi < MIN_DPI:
            errors.append(f"DPIが不足しています（最小: {MIN_DPI}dpi、現在: {dpi}dpi）")

        # 色モードチェック（RGB/RGBAが要件）
        if color_mode not in ['RGB', 'RGBA']:
            if color_mode == 'L':
                errors.append(f"グレースケール画像は受け付けません（RGB形式にしてください）")
            else:
                errors.append(f"非対応色モードです: {color_mode}")

        is_valid = len(errors) == 0

        return {
            'is_valid': is_valid,
            'dpi': dpi,
            'color_mode': color_mode,
            'width': width,
            'height': height,
            'file_size': file_size,
            'format': image.format,
            'errors': errors,
            'warnings': warnings
        }

    except Exception as e:
        return {
            'is_valid': False,
            'dpi': None,
            'color_mode': None,
            'width': None,
            'height': None,
            'file_size': None,
            'format': None,
            'errors': [f"画像解析エラー: {str(e)}"],
            'warnings': []
        }


def compute_hash(image_bytes: bytes) -> str:
    """
    画像データのSHA-256ハッシュを計算

    Args:
        image_bytes: 画像のバイナリデータ

    Returns:
        SHA-256ハッシュ値（16進数文字列）
    """
    return hashlib.sha256(image_bytes).hexdigest()


# ============================================================
# 画像の保存先
#   本番 (Supabase 設定あり): Supabase Storage の非公開バケット
#   ローカル開発 (設定なし): images/ フォルダ
#
# Streamlit Cloud のディスクは再起動で消えるため、本番では
# 必ず Storage に保存する（2026-12-22 画像消失の修正）。
# image_path には Storage の場合 "sb://<バケット>/<パス>" を入れる。
# ============================================================

STORAGE_BUCKET = "receipt-images"
STORAGE_PREFIX = "sb://"


def _guess_image_type(image_bytes: bytes) -> Tuple[str, str]:
    """画像の先頭バイトから (拡張子, content-type) を返す"""
    if image_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    return "jpg", "image/jpeg"


def _storage_client():
    """Supabase クライアント（設定が無ければ None）"""
    from database import _get_supabase_client
    return _get_supabase_client()


def _ensure_bucket(client) -> None:
    """非公開バケットが無ければ作る"""
    try:
        client.storage.get_bucket(STORAGE_BUCKET)
    except Exception:
        client.storage.create_bucket(STORAGE_BUCKET, options={"public": False})


def build_storage_path(image_bytes: bytes, now: Optional[datetime] = None) -> str:
    """Storage 内のパス: YYYY/MM/receipt_<日時>_<ハッシュ先頭12桁>.<拡張子>"""
    now = now or datetime.now()
    ext, _ = _guess_image_type(image_bytes)
    short_hash = compute_hash(image_bytes)[:12]
    return f"{now.strftime('%Y/%m')}/receipt_{now.strftime('%Y%m%d_%H%M%S')}_{short_hash}.{ext}"


def save_image(image_bytes: bytes, receipt_id: int, client=None) -> str:
    """
    画像を保存して、receipts.image_path に入れる文字列を返す。

    Supabase が使えるときは Storage に保存する。失敗したら例外を投げる
    （黙ってローカルに保存すると、また画像が消えるため）。
    """
    client = client if client is not None else _storage_client()

    if client is not None:
        path = build_storage_path(image_bytes)
        _, content_type = _guess_image_type(image_bytes)
        _ensure_bucket(client)
        client.storage.from_(STORAGE_BUCKET).upload(
            path, image_bytes, {"content-type": content_type, "upsert": "false"}
        )
        return f"{STORAGE_PREFIX}{STORAGE_BUCKET}/{path}"

    # ---- ローカル開発用 ----
    now = datetime.now()
    image_dir = Path('images') / now.strftime('%Y/%m')
    image_dir.mkdir(parents=True, exist_ok=True)
    ext, _ = _guess_image_type(image_bytes)
    filepath = image_dir / f"receipt_{receipt_id}_{now.strftime('%Y%m%d_%H%M%S')}.{ext}"
    with open(filepath, 'wb') as f:
        f.write(image_bytes)
    return str(filepath)


def get_image_path(relative_path: str) -> Optional[Path]:
    """ローカル保存画像の Path（無ければ None）"""
    filepath = Path(relative_path)
    if filepath.exists():
        return filepath
    return None


def load_image_bytes(image_path: str, client=None) -> Optional[bytes]:
    """image_path から画像のバイト列を読む（Storage・ローカル両対応）"""
    if not image_path:
        return None
    if image_path.startswith(STORAGE_PREFIX):
        bucket, _, path = image_path[len(STORAGE_PREFIX):].partition("/")
        client = client if client is not None else _storage_client()
        if client is None:
            return None
        try:
            return client.storage.from_(bucket).download(path)
        except Exception as e:
            print(f"Storage 画像読み込みエラー: {e}")
            return None
    filepath = get_image_path(image_path)
    if filepath is None:
        return None
    return filepath.read_bytes()


def load_image_for_display(relative_path: str) -> Optional[Image.Image]:
    """表示用に画像をロード（無ければ None）"""
    data = load_image_bytes(relative_path)
    if data is None:
        return None
    try:
        return Image.open(io.BytesIO(data))
    except Exception as e:
        print(f"画像ロードエラー: {str(e)}")
        return None


def auto_crop_receipt(image_bytes: bytes) -> bytes:
    """
    レガシー互換用の no-op 関数。
    Claude Vision API が背景込みの画像でも十分に認識できるため、
    現在は画像を加工せずそのまま返します。
    (opencv/numpy 依存を削除したため実装も削除)
    """
    return image_bytes
