import os
import sys
import mimetypes
import hashlib
import io
import re
from pathlib import Path

import folder_paths

from PIL import Image, ImageOps, ImageDraw, ImageFont

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".opus", ".wma"}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".mpeg", ".mpg"}
TXT_EXTS = {".txt"}

temp_dir = folder_paths.get_temp_directory()

def normalize_path(path):
    path = os.path.expanduser(str(path or "").strip())
    path = re.sub(r"^([A-Za-z]):(?![\\/])", r"\1:\\", path)
    return os.path.normpath(path) if path else ""

def classify_file(path):
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in TXT_EXTS:
        return "txt"
    return "other"

def _matches_filter(path, file_type):
    kind = classify_file(path)
    return {
        "All files": True,
        "Images": kind == "image",
        "Audio": kind == "audio",
        "Videos": kind == "video",
        "TXT": kind == "txt",
    }.get(file_type, True)

def _created_time(path, stat):
    # st_ctime is metadata-change time on Linux, not creation time.
    return getattr(stat, "st_birthtime", None)

def list_directory(path, file_type="All files", sort_by="Filename (ascending)"):
    path = normalize_path(path)
    if not path or not os.path.isdir(path):
        raise NotADirectoryError(f"Not a directory: {path}")

    items = []
    with os.scandir(path) as entries:
        for entry in entries:
            try:
                if not entry.is_file(follow_symlinks=True):
                    continue
                if not _matches_filter(entry.path, file_type):
                    continue
                st = entry.stat(follow_symlinks=True)
                items.append({
                    "name": entry.name,
                    "path": normalize_path(entry.path),
                    "extension": Path(entry.name).suffix.lower(),
                    "category": classify_file(entry.path),
                    "size": st.st_size,
                    "created": _created_time(entry.path, st),
                    "modified": st.st_mtime,
                })
            except (PermissionError, FileNotFoundError, OSError):
                continue

    reverse = sort_by.endswith("(descending)")
    if sort_by.startswith("Created"):
        items.sort(key=lambda x: (x["created"], x["name"].casefold()), reverse=reverse)
    elif sort_by.startswith("Modified"):
        items.sort(key=lambda x: (x["modified"], x["name"].casefold()), reverse=reverse)
    else:
        items.sort(key=lambda x: x["name"].casefold(), reverse=reverse)
    return {"path": path, "items": items}

def filesystem_roots():
    if os.name == "nt":
        import string
        import ctypes
        drives = []
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for i, letter in enumerate(string.ascii_uppercase):
            if bitmask & (1 << i):
                drives.append({"name": f"{letter}:\\", "path": f"{letter}:\\"})
        return drives
    return [{"name": "/", "path": "/"}]

def list_directories(path):
    path = normalize_path(path)
    if not os.path.isdir(path):
        raise NotADirectoryError(path)
    result = []
    with os.scandir(path) as entries:
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=True):
                    result.append({"name": entry.name, "path": normalize_path(entry.path)})
            except (PermissionError, OSError):
                continue
    result.sort(key=lambda x: x["name"].casefold())
    return result

def _thumbnail_cache_dir():
    base = os.path.join(temp_dir, "comfyui_file_explorer")
    os.makedirs(base, exist_ok=True)
    return base

def _cache_key(path, stat, size=256):
    raw = f"{path}|{stat.st_mtime_ns}|{stat.st_size}|{size}".encode("utf-8", "replace")
    return hashlib.sha256(raw).hexdigest()

def _video_thumbnail(path, size):
    import subprocess
    canvas = None
    ffmpeg = "ffmpeg"
    
    # Try seeking to 1 second first; if the video is too short, retry without -ss
    commands = [
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", "1", "-i", path, "-frames:v", "1", "-vf", 
         f"scale={size}:{size}:force_original_aspect_ratio=decrease", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", path, "-frames:v", "1", "-vf", 
         f"scale={size}:{size}:force_original_aspect_ratio=decrease", "-f", "image2pipe", "-vcodec", "mjpeg", "-"]
    ]
    
    for cmd in commands:
        try:
            proc = subprocess.run(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20, check=True
            )
            canvas = Image.open(io.BytesIO(proc.stdout)).convert("RGB")
            break
        except Exception:
            continue

    if canvas is None:
        return _icon_thumbnail("video", Path(path).suffix.lower(), size)
    canvas.thumbnail((size, size), Image.Resampling.LANCZOS)
    tile = Image.new("RGB", (size, size), (38, 38, 38))
    tile.paste(canvas, ((size-canvas.width)//2, (size-canvas.height)//2))
    return tile

def _hicon_to_pil(hicon, target_size):
    """Draw an HICON onto a PIL RGB image at target_size."""
    import win32gui
    import win32ui
    import win32con

    screen_dc = win32gui.GetDC(0)
    src_dc = win32ui.CreateDCFromHandle(screen_dc)
    mem_dc = src_dc.CreateCompatibleDC()
    hbmp = win32ui.CreateBitmap()
    try:
        hbmp.CreateCompatibleBitmap(src_dc, target_size, target_size)
        old_bmp = mem_dc.SelectObject(hbmp)
        mem_dc.FillSolidRect((0, 0, target_size, target_size), 0x00262626)  # RGB(38, 38, 38)
        win32gui.DrawIconEx(
            mem_dc.GetSafeHdc(),
            0,
            0,
            hicon,
            target_size,
            target_size,
            0,
            0,
            win32con.DI_NORMAL,
        )
        bmpinfo = hbmp.GetInfo()
        bmpstr = hbmp.GetBitmapBits(True)
        im = Image.frombuffer(
            "RGB",
            (bmpinfo["bmWidth"], bmpinfo["bmHeight"]),
            bmpstr,
            "raw",
            "BGRX",
            0,
            1,
        ).copy()
        mem_dc.SelectObject(old_bmp)
        return im
    finally:
        win32gui.DeleteObject(hbmp.GetHandle())
        mem_dc.DeleteDC()
        src_dc.DeleteDC()
        win32gui.ReleaseDC(0, screen_dc)

def _shell_image_list_icon(path, image_list_size, target_size):
    """
    Retrieve a native Windows Shell icon from a high-resolution
    system image list.

    image_list_size:
        4 = SHIL_JUMBO (256x256)
        2 = SHIL_EXTRALARGE (48x48)
    """
    import ctypes
    from ctypes import wintypes
    import win32gui

    class SHFILEINFO(ctypes.Structure):
        _fields_ = [
            ("hIcon", wintypes.HICON),
            ("iIcon", ctypes.c_int),
            ("dwAttributes", wintypes.DWORD),
            ("szDisplayName", wintypes.WCHAR * 260),
            ("szTypeName", wintypes.WCHAR * 80),
        ]

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    # Get the system image-list index for this file.
    SHGFI_SYSICONINDEX = 0x00004000

    info = SHFILEINFO()

    SHGetFileInfoW = shell32.SHGetFileInfoW
    SHGetFileInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(SHFILEINFO),
        wintypes.UINT,
        wintypes.UINT,
    ]
    SHGetFileInfoW.restype = ctypes.c_size_t

    result = SHGetFileInfoW(
        str(path),
        0,
        ctypes.byref(info),
        ctypes.sizeof(info),
        SHGFI_SYSICONINDEX,
    )

    if not result:
        return None

    # IID_IImageList
    iid = GUID(
        0x46EB5926,
        0x582E,
        0x4017,
        (ctypes.c_ubyte * 8)(
            0x9F, 0xDF, 0xE8, 0x99, 0x8D, 0xAA, 0x09, 0x50
        ),
    )

    SHGetImageList = shell32.SHGetImageList
    SHGetImageList.argtypes = [
        ctypes.c_int,
        ctypes.POINTER(GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    SHGetImageList.restype = ctypes.c_long

    image_list = ctypes.c_void_p()

    hr = SHGetImageList(
        image_list_size,
        ctypes.byref(iid),
        ctypes.byref(image_list),
    )

    if hr < 0 or not image_list.value:
        return None
    
    vtable = None
    
    try:
        # IImageList::GetIcon is method number 10 in the COM vtable.
        vtable = ctypes.cast(
            image_list,
            ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)),
        ).contents

        GetIcon = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.POINTER(wintypes.HICON),
        )(vtable[10])

        ILD_TRANSPARENT = 0x00000001

        hicon = wintypes.HICON()

        hr = GetIcon(
            image_list,
            info.iIcon,
            ILD_TRANSPARENT,
            ctypes.byref(hicon),
        )

        if hr < 0 or not hicon.value:
            return None

        try:
            return _hicon_to_pil(hicon.value, target_size)
        finally:
            win32gui.DestroyIcon(hicon.value)

    finally:
        if vtable is not None:
            # Release the IImageList COM interface.
            Release = ctypes.WINFUNCTYPE(
                ctypes.c_ulong,
                ctypes.c_void_p,
            )(vtable[2])
    
            Release(image_list)

def _os_file_icon(path, size=256):
    """Extract a high-resolution native Windows file icon."""
    if os.name != "nt":
        return None

    import ctypes
    from ctypes import wintypes
    import win32gui

    extract_size = max(128, int(size))

    # 1. Extract embedded icons directly.
    # Particularly useful for EXE, DLL and ICO files.
    try:
        hicon = wintypes.HICON()
        icon_id = wintypes.UINT()

        extracted = ctypes.windll.user32.PrivateExtractIconsW(
            str(path),
            0,
            extract_size,
            extract_size,
            ctypes.byref(hicon),
            ctypes.byref(icon_id),
            1,
            0,
        )

        if extracted and extracted != 0xFFFFFFFF and hicon.value:
            try:
                return _hicon_to_pil(hicon.value, size)
            finally:
                win32gui.DestroyIcon(hicon.value)

    except Exception:
        pass

    # 2. Try the Windows Shell Jumbo Image List (256x256).
    # This is the important fix for associated file-type icons.
    try:
        im = _shell_image_list_icon(
            path,
            image_list_size=4,  # SHIL_JUMBO
            target_size=size,
        )

        if im is not None:
            return im

    except Exception:
        pass

    # 3. Try the Extra Large Image List (48x48).
    try:
        im = _shell_image_list_icon(
            path,
            image_list_size=2,  # SHIL_EXTRALARGE
            target_size=size,
        )

        if im is not None:
            return im

    except Exception:
        pass

    # 4. Legacy fallback for older Windows configurations.
    try:
        class SHFILEINFO(ctypes.Structure):
            _fields_ = [
                ("hIcon", wintypes.HICON),
                ("iIcon", ctypes.c_int),
                ("dwAttributes", wintypes.DWORD),
                ("szDisplayName", wintypes.WCHAR * 260),
                ("szTypeName", wintypes.WCHAR * 80),
            ]

        SHGFI_ICON = 0x00000100
        SHGFI_LARGEICON = 0x000000000

        shi = SHFILEINFO()

        res = ctypes.windll.shell32.SHGetFileInfoW(
            str(path),
            0,
            ctypes.byref(shi),
            ctypes.sizeof(shi),
            SHGFI_ICON | SHGFI_LARGEICON,
        )

        if res and shi.hIcon:
            try:
                return _hicon_to_pil(shi.hIcon, 32).resize(
                    (size, size),
                    Image.Resampling.LANCZOS,
                )
            finally:
                win32gui.DestroyIcon(shi.hIcon)

    except Exception:
        pass

    return None

def make_thumbnail(path, size=256):
    path = normalize_path(path)
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    kind = classify_file(path)
    stat = os.stat(path)
    key = _cache_key(path, stat, size)
    cache_path = os.path.join(_thumbnail_cache_dir(), key + ".jpg")
    if os.path.exists(cache_path):
        with open(cache_path, "rb") as f:
            return f.read(), "image/jpeg"

    canvas = None
    if kind == "image":
        try:
            with Image.open(path) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((size, size), Image.Resampling.LANCZOS)
                canvas = Image.new("RGB", (size, size), (38, 38, 38))
                x, y = (size - im.width) // 2, (size - im.height) // 2
                canvas.paste(im, (x, y))
        except Exception:
            pass
    elif kind == "video":
        canvas = _video_thumbnail(path, size)

    # Try pulling the native OS file icon (e.g. .exe custom icons, document types)
    if canvas is None:
        os_icon = _os_file_icon(path, size)
        if os_icon is not None:
            canvas = Image.new("RGB", (size, size), (38, 38, 38))
            os_icon.thumbnail((int(size * 0.75), int(size * 0.75)), Image.Resampling.LANCZOS)
            x, y = (size - os_icon.width) // 2, (size - os_icon.height) // 2
            canvas.paste(os_icon, (x, y))

    # Fallback to styled icon card if OS icon isn't available
    if canvas is None:
        canvas = _icon_thumbnail(kind, Path(path).suffix.lower(), size)

    out = io.BytesIO()
    canvas.save(out, format="JPEG", quality=86)
    data = out.getvalue()
    with open(cache_path, "wb") as f:
        f.write(data)
    return data, "image/jpeg"

def _icon_thumbnail(kind, ext, size):
    colors = {"audio": (95, 75, 145), "video": (65, 105, 145),
              "txt": (90, 105, 90), "other": (85, 85, 85)}
    im = Image.new("RGB", (size, size), colors.get(kind, (80, 80, 80)))
    draw = ImageDraw.Draw(im)
    label = {"audio": "AUDIO", "video": "VIDEO", "txt": "TXT", "other": ext[1:8].upper() or "FILE"}.get(kind, "FILE")
    
    # Scale font size dynamically relative to thumbnail size (approx 22% of box size)[cite: 2]
    font_size = max(12, int(size * 0.22))
    font = None
    for font_name in ["arial.ttf", "DejaVuSans-Bold.ttf", "consola.ttf"]:
        try:
            font = ImageFont.truetype(font_name, font_size)
            break
        except Exception:
            continue
    if font is None:
        font = ImageFont.load_default()

    try:
        bbox = draw.textbbox((0, 0), label, font=font)
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        x = (size - w) / 2 - bbox[0]
        y = (size - h) / 2 - bbox[1]
        draw.text((x, y), label, fill="white", font=font)
    except Exception:
        draw.text((size // 4, size // 3), label, fill="white", font=font)
    return im

def load_image_tensor(path):
    import torch
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        # Standard Comfy IMAGE is a [B,H,W,C] float tensor.
        import numpy as np
        arr = np.asarray(im).astype(np.float32) / 255.0
        return torch.from_numpy(arr).unsqueeze(0)

def read_text_file(path, encoding="utf-8"):
    # utf-8-sig gracefully handles BOM; errors are surfaced to the node policy.
    if encoding.lower() == "utf-8":
        encoding = "utf-8-sig"
    return Path(path).read_text(encoding=encoding)

def load_audio_native(path):
    # ComfyUI AUDIO is a dict with [batch, channels, samples] waveform.
    try:
        import torchaudio
        waveform, sample_rate = torchaudio.load(path)
    except Exception:
        try:
            import soundfile as sf
            data, sample_rate = sf.read(path, dtype="float32", always_2d=True)
            import torch
            waveform = torch.from_numpy(data.T.copy())
        except Exception as exc:
            raise RuntimeError("Audio decoding requires torchaudio or soundfile.") from exc
    return {"waveform": waveform.unsqueeze(0).float(), "sample_rate": int(sample_rate)}

def load_video_native(path):
    try:
        from comfy_api.latest import InputImpl
        return InputImpl.VideoFromFile(path)
    except Exception as exc:
        raise RuntimeError("Native VIDEO loading requires comfy_api.latest.InputImpl.VideoFromFile.") from exc

