package main

import (
	"encoding/binary"
	"image/png"
	"io"
	"os"
	"strconv"
)

const (
	clean = iota
	decodeFailed
	mediaPolicy
	scanError
)

// Check the chunk boundaries and reject animation before the standard library
// reads and validates the original chunks and decodes the pixels.
func checkStaticChunks(input io.ReaderAt, size int64) int {
	var chunk [8]byte
	offset := int64(8)
	for count := 0; count < 1_000_000 && offset <= size-12; count++ {
		if _, err := input.ReadAt(chunk[:], offset); err != nil {
			return decodeFailed
		}
		length := int64(binary.BigEndian.Uint32(chunk[:4]))
		if length > 1<<31-1 || length > size-offset-12 {
			return decodeFailed
		}
		offset += length + 12
		switch string(chunk[4:]) {
		case "acTL", "fcTL", "fdAT":
			return mediaPolicy
		case "IEND":
			if length == 0 && offset == size {
				return clean
			}
			return decodeFailed
		}
	}
	return decodeFailed
}

func validate(input *os.File, maxPixels, maxBytes int64) int {
	info, err := input.Stat()
	if err != nil {
		return scanError
	}
	if !info.Mode().IsRegular() {
		return mediaPolicy
	}

	// IHDR is the first chunk. Its bit depth bounds the largest raster the
	// decoder can allocate, including palettes or transparent pixels.
	var header [25]byte
	if _, err := input.ReadAt(header[:], 0); err != nil {
		return decodeFailed
	}
	config, err := png.DecodeConfig(input)
	if err != nil {
		return decodeFailed
	}
	width, height := int64(config.Width), int64(config.Height)
	bytesPerPixel := int64(4)
	if header[24] == 16 {
		bytesPerPixel = 8
	}
	if width < 1 || height < 1 || width > maxPixels/height || width*height > maxBytes/bytesPerPixel {
		return mediaPolicy
	}

	if verdict := checkStaticChunks(input, info.Size()); verdict != clean {
		return verdict
	}
	if _, err := input.Seek(0, io.SeekStart); err != nil {
		return scanError
	}
	decoded, err := png.Decode(input)
	if err != nil || decoded.Bounds().Dx() != config.Width || decoded.Bounds().Dy() != config.Height {
		return decodeFailed
	}
	return clean
}

func run(args []string) int {
	if len(args) != 3 {
		return scanError
	}
	maxPixels, pixelError := strconv.ParseInt(args[1], 10, 64)
	maxBytes, byteError := strconv.ParseInt(args[2], 10, 64)
	if pixelError != nil || byteError != nil || maxPixels <= 0 || maxBytes <= 0 {
		return scanError
	}
	input, err := os.Open(args[0])
	if err != nil {
		return scanError
	}
	defer input.Close()
	return validate(input, maxPixels, maxBytes)
}

func main() {
	os.Exit(run(os.Args[1:]))
}
