import json
import os
from pathlib import Path

import torch
import numpy as np
from PIL import Image

from .utils import (
    classify_file, load_image_tensor, read_text_file, normalize_path,
    load_audio_native, load_video_native,
)

MAX_MEDIA_OUTPUTS = 9

class FileExplorer:
    """
    File browser node.

    Output contract (fixed backend slots):
      0 selected_paths_list  -- ComfyUI execution list
      1 selected_paths       -- newline-separated STRING
      2 images               -- custom IMAGE_LIST (list of CHW/HWC tensors)
      3..10 dynamic media/text slots, displayed/retyped by the frontend

    Note: IMAGE_LIST is intentionally a custom type. Standard ComfyUI IMAGE
    consumers expect a [B,H,W,C] tensor and cannot consume differently-sized
    tensors packed into a normal IMAGE batch.
    """

    CATEGORY = "utils/files"
    FUNCTION = "execute"
    RETURN_TYPES = (
        "STRING", "STRING", "IMAGE_LIST",
        "*", "*", "*", "*", "*", "*", "*", "*", "*",
    )
    RETURN_NAMES = (
        "selected_paths_list", "selected_paths", "images",
        "slot_1", "slot_2", "slot_3", "slot_4",
        "slot_5", "slot_6", "slot_7", "slot_8", "slot_9",
    )
    OUTPUT_IS_LIST = (True, False, False, False, False, False,
                      False, False, False, False, False, False)
    
    DESCRIPTION = """Simple node made by ChatGPT.

Allows you to navigate through your directories, select multiple files of any type and output them.

Up to 9 files can be selected and directly retrieved from 'slot' outputs. 

Extra selected files can be retrieved by connecting the 'selected_paths' output to the 'File Explorer (Get Path by Index)' node then connect that one to a node that loads that type of file by path.

'Slot' outputs will return a proper IMAGE, AUDIO, VIDEO or STRING based on the type of file - STRING will be for any non image/audio/video file and if its a '.txt' file then it will contain its contents, otherwise it will be the full path for that file.

The 'images' output is a List of all selected image tensors and to retrieve images from that you need to connect it to either the 'File Explorer (Image Splitter)' or 'File Explorer (Get Image by Index)' nodes.

For video thumbnails you need FFMPEG properly installed.

Using the operative system's file icons/thumbnails as thumbnails for miscellaneous file types is only possible on Windows. 

You can add this node inside a subgraph and expose its main custom UI to the subgraph's widgets - it was designed with that in mind. Well, at least it works on a old version of comfyui-frontend-package (1.45.21) but after that version they added a bug that made such custom widgets impossible to expose and I'm not sure if its already fixed or if it ever will be: https://github.com/Comfy-Org/ComfyUI/issues/15189
"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "current_directory": ("STRING", {"default": "", "multiline": False}),
                "sort_by": ([
                    "Filename (ascending)", "Filename (descending)",
                    "Created time (ascending)", "Created time (descending)",
                    "Modified time (ascending)", "Modified time (descending)",
                ],),
                "file_type": (["All files", "Images", "Audio", "Videos", "TXT"],),
                "thumbnail_size": ("INT", {"default": 128, "min": 32, "max": 512, "step": 16}),
                "txt_encoding": (["UTF-8", "ANSI"],),
                "fallback_policy": (["Error", "Return None"],),
            },
            "optional": {
                # Frontend hides this ordinary STRING widget, but its value is
                # serialized with the workflow and delivered to execute().
                "explorer_state": ("STRING", {"default": "{}", "multiline": False}),
            },
        }
    
    @classmethod
    def IS_CHANGED(cls, **kwargs):
        """
        Invalidate the cache when:
        - Any node input changes.
        - Any selected file is modified, replaced, or deleted.
    
        Uses filesystem metadata rather than reading entire files into memory.
        """
        try:
            state = json.loads(kwargs.get("explorer_state") or "{}")
        except (TypeError, ValueError):
            state = {}
    
        selected = state.get("selected_paths", [])
        if not isinstance(selected, list):
            selected = []
    
        file_fingerprints = []
    
        for path in selected:
            if not isinstance(path, str) or not path.strip():
                continue
    
            path = normalize_path(path)
    
            try:
                stat = os.stat(path)
    
                fingerprint = {
                    "path": path,
                    "exists": True,
                    "size": stat.st_size,
                    "mtime_ns": getattr(
                        stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000)
                    ),
                    "ctime_ns": getattr(
                        stat, "st_ctime_ns", int(stat.st_ctime * 1_000_000_000)
                    ),
                    "inode": getattr(stat, "st_ino", None),
                    "device": getattr(stat, "st_dev", None),
                }
    
            except OSError as exc:
                fingerprint = {
                    "path": path,
                    "exists": False,
                    "error": exc.errno,
                }
    
            file_fingerprints.append(fingerprint)
    
        return json.dumps(
            {
                "inputs": kwargs,
                "selected_files": file_fingerprints,
            },
            sort_keys=True,
            default=str,
        )
    

    def execute(self, current_directory, sort_by, file_type, thumbnail_size,
                txt_encoding, fallback_policy, explorer_state="{}"):
        try:
            state = json.loads(explorer_state or "{}")
        except Exception:
            state = {}

        selected = state.get("selected_paths", [])
        if not isinstance(selected, list):
            selected = []

        # Stable de-duplication while preserving the user's selection order.
        selected = list(dict.fromkeys(
            normalize_path(p) for p in selected if isinstance(p, str) and p.strip()
        ))

        paths_string = "\n".join(selected)
        images = []
        media_values = []

        for path in selected:
            category = classify_file(path)
            if not os.path.isfile(path):
                if fallback_policy == "Error":
                    raise FileNotFoundError(
                        f"File Explorer: selected file no longer exists:\n{path}"
                    )
                media_values.append((category, None))
                continue

            if category == "image":
                try:
                    images.append(load_image_tensor(path))
                    media_values.append(("image", images[-1]))
                except Exception as exc:
                    if fallback_policy == "Error":
                        raise RuntimeError(f"Could not load image '{path}': {exc}") from exc
                    media_values.append(("image", None))
            elif category == "txt":
                try:
                    encoding = "utf-8-sig" if txt_encoding == "UTF-8" else ("mbcs" if os.name == "nt" else "cp1252")
                    value = read_text_file(path, encoding)
                    media_values.append(("text", value))
                except Exception as exc:
                    if fallback_policy == "Error":
                        raise RuntimeError(f"Could not read text file '{path}': {exc}") from exc
                    media_values.append(("text", None))
            elif category == "audio":
                try:
                    media_values.append(("audio", load_audio_native(path)))
                except Exception as exc:
                    if fallback_policy == "Error":
                        raise RuntimeError(f"Could not load audio '{path}': {exc}") from exc
                    media_values.append(("audio", None))
            elif category == "video":
                try:
                    media_values.append(("video", load_video_native(path)))
                except Exception as exc:
                    if fallback_policy == "Error":
                        raise RuntimeError(f"Could not load video '{path}': {exc}") from exc
                    media_values.append(("video", None))
            else:
                media_values.append(("other", path))

        # Dynamic slots are emitted in selection order. The frontend displays
        # their names/types based on the saved selection metadata.
        slots = [None] * MAX_MEDIA_OUTPUTS
        for i, (kind, value) in enumerate(media_values[:MAX_MEDIA_OUTPUTS]):
            slots[i] = value

        return (selected, paths_string, images, *slots)


class FileExplorerImageSplitter:
    CATEGORY = "utils/files"
    FUNCTION = "split"
    RETURN_TYPES = ("IMAGE",) * 10
    RETURN_NAMES = tuple(f"image{i}" for i in range(1, 11))
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"images": ("IMAGE_LIST",)}}
    def split(self, images):
        if not isinstance(images, (list, tuple)):
            raise TypeError("Expected the File Explorer IMAGE_LIST collection.")
        return tuple(images[i] if i < len(images) else None for i in range(10))


class FileExplorerGetImageByIndex:
    CATEGORY = "utils/files"
    FUNCTION = "get_image"
    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("image",)
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"images": ("IMAGE_LIST",), "index": ("INT", {"default": 0, "min": 0, "max": 100000})}}
    def get_image(self, images, index):
        if not isinstance(images, (list, tuple)):
            raise TypeError("Expected the File Explorer IMAGE_LIST collection.")
        if index >= len(images):
            raise IndexError(f"Image index {index} is out of range.")
        return (images[index],)


class FileExplorerGetPathByIndex:
    CATEGORY = "utils/files"
    FUNCTION = "get_path"
    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("file_path",)
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"selected_paths": ("STRING", {"default": ""}), "index": ("INT", {"default": 0, "min": 0, "max": 100000})}}
    def get_path(self, selected_paths, index):
        if not isinstance(selected_paths, str):
            raise TypeError("Expected the File Explorer selected_paths (STRING) collection.")
        paths = selected_paths.splitlines()
        if index >= len(paths):
            raise IndexError(f"Path index {index} is out of range.")
        return (paths[index],)

