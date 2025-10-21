# AsciiPlay

AsciiPlay is a Python tool that converts videos or images into source code for various programming languages (C, Go, Java, Rust). The generated code displays the input as animated ASCII art (for videos) or static ASCII art (for images) directly in the terminal.

## Features

- Converts videos and images to Unicode Braille ASCII art.
- Generates source code for C, Go, Java, and Rust.
- Supports color and grayscale output.
- Efficient keyframe/delta compression for video playback.
- Easy integration into your own projects.

## Installation
   ```sh
   pip install -r requirements.txt
   ```

   *Calls ffmpeg externally*

## Usage

The script automatically detects whether the input is a video or an image based on the file extension.

```sh
python main.py <input_file> [options] [--c] [--go] [--java] [--rust]
```

### Options

- `--video`, `-v` : Force video mode, overriding file extension detection.
- `--image`, `-i` : Force image mode, overriding file extension detection.
- `--fps <value>` : Frames per second for video (default: 5)
- `--width <value>` : Width in characters (default: 80)
- `--height <value>` : Height in lines (default: 40)
- `--color` : Enable color output (default)
- `--nocolor` : Disable color output
- `--keyframe <value>` : Keyframe interval for video (default: 12)
- `--output <filename>` : Base name for the output file(s) with the appropriate extension (default: "image" or "video").
- `--c`, `--go`, `--java`, `--rust` : Generate code for the specified language(s). You can generate for multiple languages at once.

### Example Commands

#### Generate Rust code from a video

```sh
python main.py video.webm --rust --fps 10 --width 80 --height 40 --output ascii_video
```
*(This will generate `ascii_video.rs`)*

#### Generate C code from an image

```sh
python main.py image.webp --c --width 100 --height 50 --output ascii_image
```
*(This will generate `ascii_image.h`)*

## Using the Generated Code

### C

1.  Generate the header file (e.g., `video.h`).
2.  Create a `main.c` file and include the generated header.
3.  Compile your program.

    **`main.c`:**
    ```c
    #include "video.h" // or "image.h"

    int main() {
        play_ascii_video(); // or show_ascii_image();
        return 0;
    }
    ```

### Go

1.  Generate the Go file (e.g., `video.go`).
2.  Create a `main.go` file in the same directory. Both files will be part of the `main` package.
3.  Compile and run.

    **`main.go`:**
    ```go
    package main

    func main() {
        PlayASCIIVideo() // or ShowASCIIImage()
    }
    ```


### Java

1.  Generate the Java file (e.g., `AsciiVideo.java`).
2.  Create a `Main.java` file in the same directory.
3.  Compile and run.

    **`Main.java`:**
    ```java
    public class Main {
        public static void main(String[] args) {
            AsciiVideo.PlayASCIIVideo(); // or AsciiImage.ShowASCIIImage();
        }
    }
    ```


### Rust

1.  Generate the Rust file (e.g., `video.rs`).
2.  Create a `main.rs` file that declares the generated file as a module.
3.  Compile and run.

    **`main.rs`:**
    ```rust
    mod video; // or mod image;

    fn main() {
        video::play_ascii_video(); // or image::show_ascii_image();
    }
    ```
