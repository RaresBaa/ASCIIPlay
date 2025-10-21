import cv2
import os
import subprocess
import sys
import tempfile

def frame_to_ascii(frame, width=80, color=False, height=None):
    """
    Convert frame to Unicode Braille ASCII art with optional color.
    Braille chars encode 2x4 pixels.
    """
    h, w, _ = frame.shape
    # Each Braille cell (1 character) maps to 2x4 pixels
    new_w = width * 2
    new_h = (height * 4) if height is not None else int(h * (new_w / w))
    img = cv2.resize(frame, (new_w, new_h))
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    ascii_frame = []
    for y in range(0, new_h, 4):
        line = ""
        for x in range(0, new_w, 2):
            # Each Braille char is 2 (x) × 4 (y) pixels
            dots = 0
            for dy in range(4):
                for dx in range(2):
                    yy, xx = y + dy, x + dx
                    if yy < new_h and xx < new_w:
                        brightness = gray[yy, xx]
                        if brightness < 128:  # threshold
                            # Map to Braille dot index
                            dot_map = [[0x01, 0x08], [0x02, 0x10],
                                       [0x04, 0x20], [0x40, 0x80]]
                            dots |= dot_map[dy][dx]

            braille_char = chr(0x2800 + dots)  # base U+2800
            if color:
                # Average color over the 2x4 block
                block = img[y:y+4, x:x+2]
                b, g, r = block.mean(axis=(0,1))
                line += f"\033[38;2;{int(r)};{int(g)};{int(b)}m{braille_char}\033[0m"
            else:
                line += braille_char
        ascii_frame.append(line)
    return ascii_frame


def ensure_compatible_video(input_path, width_chars, height_chars):
    """Convert any video to H.264 yuv420p for OpenCV decoding."""
    tmpfile = tempfile.NamedTemporaryFile(delete=False, suffix=".mp4")
    tmpfile.close()
    # Pre-scale to the exact pixel resolution we want for Braille conversion
    scale_w = width_chars * 2
    scale_h = height_chars * 4
    cmd = [
        "ffmpeg", "-y", "-i", input_path,
        "-vf", f"scale={scale_w}:{scale_h}",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-an",  # strip audio
        tmpfile.name
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return tmpfile.name


def process_video(path, fps, width, height, color):
    safe_path = ensure_compatible_video(path, width, height)
    cap = cv2.VideoCapture(safe_path)
    input_fps = cap.get(cv2.CAP_PROP_FPS)
    if input_fps <= 0:
        input_fps = fps
    step = max(1, int(round(input_fps / fps)))

    frames = []
    count = 0
    while True:
        ret, frame = cap.read()
        if not ret: break
        if count % step == 0:
            frames.append(frame_to_ascii(frame, width, color, height))
        count += 1
    cap.release()
    os.remove(safe_path)  # cleanup
    return frames


def process_image(path, width, height, color):
    frame = cv2.imread(path)
    return [frame_to_ascii(frame, width, color, height)]


def compress_frames_keydelta(frames, keyframe_interval):
    """
    Compress frames using periodic keyframes and per-cell deltas.
    A frame is a list[str] of equal-length lines. We treat each character
    position as a cell. If COLOR is True, ANSI sequences are embedded in the
    strings; we preserve entire cell strings for correctness.

    Output schema (Python structure rendered into C header):
      - width_chars: number of characters per line
      - height_lines: number of lines per frame
      - key_interval
      - frames: list of frame entries
        * keyframe: {"k": [line,...]}
        * delta:    {"d": [(y, x, cell_string), ...]}
    """
    if not frames:
        return {
            "width_chars": 0,
            "height_lines": 0,
            "key_interval": keyframe_interval,
            "frames": []
        }

    height_lines = len(frames[0])
    width_chars = len(frames[0][0]) if height_lines > 0 else 0

    compressed = {"width_chars": width_chars, "height_lines": height_lines,
                  "key_interval": keyframe_interval, "frames": []}

    prev_lines = None
    for idx, frame in enumerate(frames):
        is_key = (idx % keyframe_interval == 0) or prev_lines is None
        if is_key:
            compressed["frames"].append({"k": frame})
        else:
            deltas = []
            for y in range(height_lines):
                if frame[y] != prev_lines[y]:
                    deltas.append((y, frame[y] + "\n"))
            compressed["frames"].append({"d": deltas})
        prev_lines = frame
    return compressed


def c_escape(s: str) -> str:
    out = []
    for ch in s:
        code = ord(ch)
        if ch == '\\':
            out.append('\\\\')
        elif ch == '"':
            out.append('\\\"')
        elif ch == '\n':
            out.append('\\n')
        elif ch == '\t':
            out.append('\\t')
        elif code < 32:
            out.append(f"\\x{code:02X}")
        else:
            out.append(ch)
    return ''.join(out)

def generate_c(frames, output, fps, is_video, keyframe_interval = 12):
    base = "VIDEO" if is_video else "IMAGE"
    data_name = "video_data" if is_video else "image_data"
    func_name = "play_ascii_video" if is_video else "show_ascii_image"

    with open(output, "w") as f:
        f.write("#include <stdio.h>\n#include <unistd.h>\n#include <string.h>\n#include <stdlib.h>\n\n")
        f.write(f"static const int {base}_FPS = {fps};\n")
        f.write(f"static const int {base}_FRAMES = {len(frames)};\n\n")

        if is_video:
            comp = compress_frames_keydelta(frames, keyframe_interval)
            height = comp["height_lines"]
            width = comp["width_chars"]
            keyint = comp["key_interval"]

            unique_strings = {}
            strings_list = []
            def intern(s):
                if s not in unique_strings:
                    unique_strings[s] = len(strings_list)
                    strings_list.append(s)
                return unique_strings[s]

            encoded_entries = []
            for entry in comp["frames"]:
                if "k" in entry:
                    key_lines = entry["k"]
                    idxs = [intern("\n")]
                    for ln in key_lines:
                        idxs.append(intern(ln + "\n"))
                    encoded_entries.append(("k", idxs))
                else:
                    deltas = entry["d"]
                    packed = [(y, intern(line)) for (y, line) in deltas]
                    encoded_entries.append(("d", packed))

            f.write(f"static const int {base.upper()}_WIDTH_CHARS = {width};\n")
            f.write(f"static const int {base.upper()}_HEIGHT_LINES = {height};\n")
            f.write(f"static const int {base.upper()}_KEY_INTERVAL = {keyint};\n\n")

            f.write(f"static const char* {base}_str_pool[] = {{\n")
            for s in strings_list:
                safe = c_escape(s)
                f.write(f'    \"{safe}\",\n')
            f.write("};\n\n")

            f.write("typedef struct { int kind; int offset; int count; } FrameDesc;\n")
            f.write("typedef struct { short y; int str_index; } DeltaLine;\n\n")

            key_idx_flat = []
            delta_flat = []
            frame_descs = []
            for kind, payload in encoded_entries:
                if kind == "k":
                    off = len(key_idx_flat)
                    key_idx_flat.extend(payload)
                    frame_descs.append((0, off, len(payload)))
                else:
                    off = len(delta_flat)
                    delta_flat.extend(payload)
                    frame_descs.append((1, off, len(payload)))

            f.write(f"static const int {base}_key_indices[] = {{\n")
            for v in key_idx_flat:
                f.write(f"    {v},\n")
            f.write("};\n\n")

            f.write(f"static const DeltaLine {base}_deltas[] = {{\n")
            for (y, si) in delta_flat:
                f.write(f"    {{ {y}, {si} }},\n")
            f.write("};\n\n")

            f.write(f"static const FrameDesc {base}_frames_desc[] = {{\n")
            for (kind, off, cnt) in frame_descs:
                f.write(f"    {{ {kind}, {off}, {cnt} }},\n")
            f.write("};\n\n")

            f.write(f"void {func_name}() {{\n")
            f.write(f"    char** lines = (char**)malloc(sizeof(char*) * {base.upper()}_HEIGHT_LINES);\n")
            f.write(f"    for (int i = 0; i < {base.upper()}_HEIGHT_LINES; ++i) lines[i] = NULL;\n")
            f.write(f"    for (int i=0; i<{base.upper()}_FRAMES; i++) {{\n")
            f.write(f"        FrameDesc d = {base}_frames_desc[i];\n")
            f.write("        if (d.kind == 0) {\n")
            f.write(f"            for (int y=0; y<{base.upper()}_HEIGHT_LINES; ++y) {{ if (lines[y]) {{ free(lines[y]); lines[y]=NULL; }} }}\n")
            f.write("            int idx = d.offset;\n")
            f.write("            idx += 1;\n")
            f.write(f"            for (int y=0; y<{base.upper()}_HEIGHT_LINES; ++y) {{\n")
            f.write(f"                const char* s = {base}_str_pool[ {base}_key_indices[idx++] ];\n")
            f.write("                size_t L = strlen(s);\n")
            f.write("                lines[y] = (char*)malloc(L+1);\n")
            f.write("                memcpy(lines[y], s, L+1);\n")
            f.write("            }\n")
            f.write("        } else {\n")
            f.write("            for (int j=0; j<d.count; ++j) {\n")
            f.write(f"                DeltaLine c = {base}_deltas[d.offset + j];\n")
            f.write(f"                const char* s = {base}_str_pool[c.str_index];\n")
            f.write("                size_t L = strlen(s);\n")
            f.write("                if (lines[c.y]) free(lines[c.y]);\n")
            f.write("                lines[c.y] = (char*)malloc(L+1);\n")
            f.write("                memcpy(lines[c.y], s, L+1);\n")
            f.write("            }\n")
            f.write("        }\n")
            f.write('        printf(\"\\033[2J\\033[H\");\n')
            f.write('        printf(\"\\n\");\n')
            f.write(f"        for (int y=0; y<{base.upper()}_HEIGHT_LINES; ++y) printf(\"%s\", lines[y] ? lines[y] : \"\");\n")
            f.write("        fflush(stdout);\n")
            f.write(f"        usleep(1000000/{base.upper()}_FPS);\n")
            f.write("    }\n")
            f.write(f"    for (int y=0; y<{base.upper()}_HEIGHT_LINES; ++y) {{ if (lines[y]) free(lines[y]); }}\n")
            f.write("    free(lines);\n")
            f.write("}\n")
        else:
            f.write(f"static const char* {base}_data[] = {{\n")
            f.write('    \"\\n\",\n')
            for line in frames[0]:
                safe = c_escape(line + "\n")
                f.write(f'    \"{safe}\",\n')
            f.write("};\n\n")
            f.write(f"void {func_name}() {{\n")
            f.write(f"    for (size_t i=0; i<sizeof({base}_data)/sizeof({base}_data[0]); ++i) printf(\"%s\", {base}_data[i]);\n")
            f.write("}\n")


def generate_go(frames, output, fps, is_video, keyframe_interval = 12):
    base = "Video" if is_video else "Image"
    func_name = "PlayASCIIVideo" if is_video else "ShowASCIIImage"

    with open(output, "w") as f:
        f.write("package main\n\n")
        if is_video:
            f.write("import (\n\t\"fmt\"\n\t\"time\"\n)\n\n")
        else:
            f.write("import (\n\t\"fmt\"\n)\n\n")
        f.write(f"const {base}FPS = {fps}\n")
        f.write(f"const {base}Frames = {len(frames)}\n\n")

        if is_video:
            comp = compress_frames_keydelta(frames, keyframe_interval)
            height = comp["height_lines"]
            width = comp["width_chars"]

            # pool strings
            unique = {}
            pool = []
            def intern(s):
                if s not in unique:
                    unique[s] = len(pool)
                    pool.append(s)
                return unique[s]

            entries = []
            for entry in comp["frames"]:
                if "k" in entry:
                    idxs = [intern("\n")]
                    for ln in entry["k"]:
                        idxs.append(intern(ln + "\n"))
                    entries.append(("k", idxs))
                else:
                    packed = [(y, intern(line)) for (y, line) in entry["d"]]
                    entries.append(("d", packed))

            # emit pool
            f.write("var videoStrPool = []string{\n")
            for s in pool:
                safe = s.replace("\\", "\\\\").replace("\"", "\\\"")
                safe = safe.replace("\n", "\\n")
                f.write(f"    \"{safe}\",\n")
            f.write("}\n\n")

            # emit flattened arrays
            key_flat = []
            delta_flat = []
            descs = []
            for kind, payload in entries:
                if kind == "k":
                    off = len(key_flat)
                    key_flat.extend(payload)
                    descs.append((0, off, len(payload)))
                else:
                    off = len(delta_flat)
                    delta_flat.extend(payload)
                    descs.append((1, off, len(payload)))

            f.write("var videoKeyIdx = []int{\n")
            for v in key_flat:
                f.write(f"    {v},\n")
            f.write("}\n\n")

            f.write("type deltaLine struct { y int; si int }\n")
            f.write("var videoDeltas = []deltaLine{\n")
            for (y, si) in delta_flat:
                f.write(f"    {{ {y}, {si} }},\n")
            f.write("}\n\n")

            f.write("type frameDesc struct { kind int; off int; cnt int }\n")
            f.write("var videoFrames = []frameDesc{\n")
            for (k, off, cnt) in descs:
                f.write(f"    {{ {k}, {off}, {cnt} }},\n")
            f.write("}\n\n")

            f.write("func PlayASCIIVideo() {\n")
            f.write("    lines := make([]string, %d)\n" % height)
            f.write("    for i:=0; i<%d; i++ {\n" % len(frames))
            f.write("        d := videoFrames[i]\n")
            f.write("        if d.kind == 0 {\n")
            f.write("            idx := d.off + 1 // skip leading newline\n")
            f.write("            for y:=0; y<%d; y++ {\n" % height)
            f.write("                lines[y] = videoStrPool[ videoKeyIdx[idx] ]\n")
            f.write("                idx++\n")
            f.write("            }\n")
            f.write("        } else {\n")
            f.write("            for j:=0; j<d.cnt; j++ {\n")
            f.write("                c := videoDeltas[d.off + j]\n")
            f.write("                lines[c.y] = videoStrPool[c.si]\n")
            f.write("            }\n")
            f.write("        }\n")
            f.write("        fmt.Print(\"\\033[2J\\033[H\")\n")
            f.write("        for y:=0; y<%d; y++ { fmt.Print(lines[y]) }\n" % height)
            f.write("        time.Sleep(time.Second / time.Duration(%d))\n" % fps)
            f.write("    }\n")
            f.write("}\n")
        else:
            f.write("var imageData = []string{\n")
            f.write("    \"\\n\",\n")
            for line in frames[0]:
                s = line + "\n"
                safe = s.replace("\\", "\\\\").replace("\"", "\\\"")
                safe = safe.replace("\n", "\\n")
                f.write(f"    \"{safe}\",\n")
            f.write("}\n\n")
            f.write("func ShowASCIIImage() {\n")
            f.write("    for _, s := range imageData { fmt.Print(s) }\n")
            f.write("}\n")


def generate_java(frames, output, fps, is_video, keyframe_interval = 12):
    base = "AsciiVideo" if is_video else "AsciiImage"
    func_name = "PlayASCIIVideo" if is_video else "ShowASCIIImage"

    with open(output, "w") as f:
        f.write("public class " + base + " {\n")
        f.write(f"    public static final int {base}FPS = {fps};\n")
        f.write(f"    public static final int {base}Frames = {len(frames)};\n\n")

        if is_video:
            comp = compress_frames_keydelta(frames, keyframe_interval)
            height = comp["height_lines"]
            width = comp["width_chars"]

            # pool strings
            unique = {}
            pool = []
            def intern(s):
                if s not in unique:
                    unique[s] = len(pool)
                    pool.append(s)
                return unique[s]

            entries = []
            for entry in comp["frames"]:
                if "k" in entry:
                    idxs = [intern("\n")]
                    for ln in entry["k"]:
                        idxs.append(intern(ln + "\n"))
                    entries.append(("k", idxs))
                else:
                    packed = [(y, intern(line)) for (y, line) in entry["d"]]
                    entries.append(("d", packed))

            # emit pool
            f.write("    public static final String[] videoStrPool = {\n")
            for s in pool:
                safe = s.replace("\\", "\\\\").replace("\"", "\\\"")
                safe = safe.replace("\n", "\\n")
                f.write(f"        \"{safe}\",\n")
            f.write("    };\n\n")

            # emit flattened arrays
            key_flat = []
            delta_flat = []
            descs = []
            for kind, payload in entries:
                if kind == "k":
                    off = len(key_flat)
                    key_flat.extend(payload)
                    descs.append((0, off, len(payload)))
                else:
                    off = len(delta_flat)
                    delta_flat.extend(payload)
                    descs.append((1, off, len(payload)))

            f.write("    public static final int[] videoKeyIdx = {\n")
            for v in key_flat:
                f.write(f"        {v},\n")
            f.write("    };\n\n")

            f.write("    public static final int[][] videoDeltas = {\n")
            for (y, si) in delta_flat:
                f.write(f"        {{ {y}, {si} }},\n")
            f.write("    };\n\n")

            f.write("    public static final int[][] videoFrames = {\n")
            for (k, off, cnt) in descs:
                f.write(f"        {{ {k}, {off}, {cnt} }},\n")
            f.write("    };\n\n")

            f.write("    public static void PlayASCIIVideo() {\n")
            f.write("        String[] lines = new String[%d];\n" % height)
            f.write("        for (int i = 0; i < %d; i++) {\n" % len(frames))
            f.write("            int[] d = videoFrames[i];\n")
            f.write("            if (d[0] == 0) {\n")
            f.write("                int idx = d[1] + 1; // skip leading newline\n")
            f.write("                for (int y = 0; y < %d; y++) {\n" % height)
            f.write("                    lines[y] = videoStrPool[videoKeyIdx[idx++]];\n")
            f.write("                }\n")
            f.write("            } else {\n")
            f.write("                for (int j = 0; j < d[2]; j++) {\n")
            f.write("                    int[] c = videoDeltas[d[1] + j];\n")
            f.write("                    lines[c[0]] = videoStrPool[c[1]];\n")
            f.write("                }\n")
            f.write("            }\n")
            f.write("            System.out.print(\"\\033[2J\\033[H\");\n")
            f.write("            for (int y = 0; y < %d; y++) {\n" % height)
            f.write("                System.out.print(lines[y]);\n")
            f.write("            }\n")
            f.write("            try {\n")
            f.write("                Thread.sleep(1000 / %d);\n" % fps)
            f.write("            } catch (InterruptedException e) {}\n")
            f.write("        }\n")
            f.write("    }\n")
        else:
            f.write("    public static final String[] imageData = {\n")
            f.write("        \"\\n\",\n")
            for line in frames[0]:
                s = line + "\n"
                safe = s.replace("\\", "\\\\").replace("\"", "\\\"")
                safe = safe.replace("\n", "\\n")
                f.write(f"        \"{safe}\",\n")
            f.write("    };\n\n")
            f.write("    public static void ShowASCIIImage() {\n")
            f.write("        for (String s : imageData) {\n")
            f.write("            System.out.print(s);\n")
            f.write("        }\n")
            f.write("    }\n")
        f.write("}\n")


def generate_rust(frames, output, fps, is_video, keyframe_interval = 12):
    base = "Video" if is_video else "Image"
    func_name = "play_ascii_video" if is_video else "show_ascii_image"

    with open(output, "w") as f:
        if is_video:
            f.write("use std::{thread, time};\n\n")
            comp = compress_frames_keydelta(frames, keyframe_interval)
            height = comp["height_lines"]
            width = comp["width_chars"]

            # Pool strings
            unique = {}
            pool = []
            def intern(s):
                if s not in unique:
                    unique[s] = len(pool)
                    pool.append(s)
                return unique[s]

            entries = []
            for entry in comp["frames"]:
                if "k" in entry:
                    idxs = [intern("\n")]
                    for ln in entry["k"]:
                        idxs.append(intern(ln + "\n"))
                    entries.append(("k", idxs))
                else:
                    packed = [(y, intern(line)) for (y, line) in entry["d"]]
                    entries.append(("d", packed))

            # Emit pool
            f.write(f"const VIDEO_STR_POOL: [&str; {len(pool)}] = [\n")
            for s in pool:
                safe = s.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n")
                f.write(f"    \"{safe}\",\n")
            f.write("];\n\n")

            # Flatten arrays
            key_flat = []
            delta_flat = []
            descs = []
            for kind, payload in entries:
                if kind == "k":
                    off = len(key_flat)
                    key_flat.extend(payload)
                    descs.append((0, off, len(payload)))
                else:
                    off = len(delta_flat)
                    delta_flat.extend(payload)
                    descs.append((1, off, len(payload)))

            f.write(f"const VIDEO_KEY_IDX: [usize; {len(key_flat)}] = [\n")
            for v in key_flat:
                f.write(f"    {v},\n")
            f.write("];\n\n")

            f.write("struct DeltaLine { y: usize, si: usize }\n")
            f.write(f"const VIDEO_DELTAS: [DeltaLine; {len(delta_flat)}] = [\n")
            for (y, si) in delta_flat:
                f.write(f"    DeltaLine {{ y: {y}, si: {si} }},\n")
            f.write("];\n\n")

            f.write("struct FrameDesc { kind: usize, off: usize, cnt: usize }\n")
            f.write(f"const VIDEO_FRAMES: [FrameDesc; {len(descs)}] = [\n")
            for (k, off, cnt) in descs:
                f.write(f"    FrameDesc {{ kind: {k}, off: {off}, cnt: {cnt} }},\n")
            f.write("];\n\n")

            # Playback function
            f.write(f"pub fn {func_name}() {{\n")
            f.write(f"    let mut lines = vec![String::new(); {height}];\n")
            f.write(f"    for d in VIDEO_FRAMES.iter() {{\n")
            f.write(f"        if d.kind == 0 {{\n")
            f.write(f"            let mut idx = d.off + 1;\n")
            f.write(f"            for y in 0..{height} {{\n")
            f.write(f"                lines[y] = VIDEO_STR_POOL[VIDEO_KEY_IDX[idx]].to_string();\n")
            f.write(f"                idx += 1;\n")
            f.write(f"            }}\n")
            f.write(f"        }} else {{\n")
            f.write(f"            for j in 0..d.cnt {{\n")
            f.write(f"                let c = &VIDEO_DELTAS[d.off + j];\n")
            f.write(f"                lines[c.y] = VIDEO_STR_POOL[c.si].to_string();\n")
            f.write(f"            }}\n")
            f.write(f"        }}\n")
            f.write(f"        print!(\"\\x1b[2J\\x1b[H\");\n")
            f.write(f"        for line in &lines {{ print!(\"{{}}\", line); }}\n")
            f.write(f"        std::io::Write::flush(&mut std::io::stdout()).unwrap();\n")
            f.write(f"        thread::sleep(time::Duration::from_millis(1000/{fps}));\n")
            f.write(f"    }}\n")
            f.write("}\n")
        else:
            f.write("use std::thread;\n\n")
            f.write(f"const IMAGE_DATA: [&str; {len(frames[0])+1}] = [\n")
            f.write("    \"\\n\",\n")
            for line in frames[0]:
                safe = line.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n") + "\\n"
                f.write(f"    \"{safe}\",\n")
            f.write("];\n\n")
            f.write(f"pub fn {func_name}() {{\n")
            f.write("    for s in IMAGE_DATA.iter() {\n")
            f.write("        print!(\"{}\", s);\n")
            f.write("    }\n")
            f.write("    std::io::Write::flush(&mut std::io::stdout()).unwrap();\n")
            f.write("}\n")


def print_usage():
        print("Usage: python main.py <input_file> [options] [--c] [--go] [--java] [--rust]")
        print("Options:")
        print("  --video, -v               Optionally force video mode")
        print("  --image, -i               Optionally force image mode")
        print("  --fps <value>             Frames per second for video (default:5)")
        print("  --width <value>           Width in characters (default:80)")
        print("  --height <value>          Height in lines (default:40)")
        print("  --color                   Enable color output (default)")
        print("  --nocolor                 Disable color output")
        print("  --keyframe <value>        Keyframe interval for video (default:12)")
        print("  --output <filename>       Output file name (default: video.c/.go/.java/.rs or image.c/.go/.java/.rs)")
        print("  --c                       Generate C code")
        print("  --go                      Generate Go code")
        print("  --java                    Generate Java code")
        print("  --rust                    Generate Rust code")


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or "--help" in args or "-h" in args:
        print_usage()
        sys.exit(0)

    input_file = args[0]

    # Auto-detect mode from file extension
    video_extensions = ['.mp4', '.avi', '.mov', '.mkv', '.webm']
    image_extensions = ['.png', '.jpg', '.jpeg', '.bmp', '.gif', '.webp']
    file_ext = os.path.splitext(input_file)[1].lower()

    mode = None
    if file_ext in video_extensions:
        mode = "video"
    elif file_ext in image_extensions:
        mode = "image"

    fps = 5
    width = 80
    height = 40
    color = True
    keyframe_interval = 12
    output_file = None
    languages = []
    i = 1
    while i < len(args):
        arg = args[i]
        if arg in ("--video", "-v"):
            mode = "video"
        elif arg in ("--image", "-i"):
            mode = "image"
        elif arg == "--fps":
            i += 1
            fps = int(args[i])
        elif arg == "--width":
            i += 1
            width = int(args[i])
        elif arg == "--height":
            i += 1
            height = int(args[i])
        elif arg == "--color":
            color = True
        elif arg == "--nocolor":
            color = False
        elif arg == "--keyframe":
            i += 1
            keyframe_interval = int(args[i])
        elif arg == "--output":
            i += 1
            output_file = args[i]
        elif arg == "--c":
            languages.append("c")
        elif arg == "--go":
            languages.append("go")
        elif arg == "--java":
            languages.append("java")
        elif arg == "--rust":
            languages.append("rust")
        elif os.path.exists(arg):
            # Ignore if it's the input file, which is already processed
            pass
        else:
            print(f"Error: Unknown argument {arg}. Use --help for usage.")
            sys.exit(1)
        i += 1
    #start generating code
    if mode == "video":
        frames = process_video(input_file, fps, width, height, color)
        for language in languages:
            output_name = output_file
            if language == "c":
                if output_file:
                    output_name = output_name + ".h"
                else:
                    output_name = "video.h"
                generate_c(frames, output_name, fps, mode == "video", keyframe_interval)
                print(f"Generated {output_name}: {os.path.getsize(output_name)} bytes")
            elif language == "go":
                if output_name:
                    output_name = output_name + ".go"
                else:
                    output_name = "video.go"
                generate_go(frames, output_name, fps, mode == "video", keyframe_interval)
                print(f"Generated {output_name}: {os.path.getsize(output_name)} bytes")
            elif language == "java":
                if output_name:
                    output_name = output_name + ".java"
                else:
                    output_name = "AsciiVideo.java"
                generate_java(frames, output_name, fps, mode == "video", keyframe_interval)
                print(f"Generated {output_name}: {os.path.getsize(output_name)} bytes")
            elif language == "rust":
                if output_name:
                    output_name = output_name + ".rs"
                else:
                    output_name = "video.rs"
                generate_rust(frames, output_name, fps, mode == "video", keyframe_interval)
                print(f"Generated {output_name}: {os.path.getsize(output_name)} bytes")
    elif mode == "image":
        frames = process_image(input_file, width, height, color)
        for language in languages:
            output_name = output_file
            if language == "c":
                if output_name:
                    output_name = output_name + ".h"
                else:
                    output_name = "image.h"
                generate_c(frames, output_name, fps, False)
                print(f"Generated {output_name}: {os.path.getsize(output_name)} bytes")
            elif language == "go":
                if output_name:
                    output_name = output_name + ".go"
                else:
                    output_name = "image.go"
                generate_go(frames, output_name, fps, False)
                print(f"Generated {output_name}: {os.path.getsize(output_name)} bytes")
            elif language == "java":
                if output_name:
                    output_name = output_name + ".java"
                else:
                    output_name = "AsciiImage.java"
                generate_java(frames, output_name, fps, False)
                print(f"Generated {output_name}: {os.path.getsize(output_name)} bytes")
            elif language == "rust":
                if output_name:
                    output_name = output_name + ".rs"
                else:
                    output_name = "image.rs"
                generate_rust(frames, output_name, fps, False)
                print(f"Generated {output_name}: {os.path.getsize(output_name)} bytes")
    else:
        print("Error: Invalid mode. Use --help for usage.")
        sys.exit(1)
