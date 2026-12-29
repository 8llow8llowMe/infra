package main

import (
	"bytes"
	"encoding/binary"
	"hash/crc32"
	"image"
	"image/png"
	"os"
	"path/filepath"
	"strconv"
	"testing"
)

func ancillary(tag string, data []byte) []byte {
	chunk := make([]byte, 12+len(data))
	binary.BigEndian.PutUint32(chunk, uint32(len(data)))
	copy(chunk[4:], tag)
	copy(chunk[8:], data)
	binary.BigEndian.PutUint32(chunk[len(chunk)-4:], crc32.ChecksumIEEE(chunk[4:len(chunk)-4]))
	return chunk
}

func beforeEnd(file, chunk []byte) []byte {
	var out bytes.Buffer
	out.Write(file[:len(file)-12])
	out.Write(chunk)
	out.Write(file[len(file)-12:])
	return out.Bytes()
}

func TestValidateStaticPNG(t *testing.T) {
	var plain bytes.Buffer
	if err := png.Encode(&plain, image.NewNRGBA(image.Rect(0, 0, 32, 32))); err != nil {
		t.Fatal(err)
	}
	metadata := ancillary("npAd", bytes.Repeat([]byte{0}, 2*1024*1024))
	corrupt := bytes.Clone(metadata)
	corrupt[len(corrupt)-1] ^= 1
	trailing := append(bytes.Clone(plain.Bytes()), 0)
	animation := ancillary("acTL", []byte{0, 0, 0, 1, 0, 0, 0, 1})
	for _, tc := range []struct {
		name           string
		data           []byte
		pixels, raster int
		want           int
	}{
		{"static", plain.Bytes(), 1024, 4096, clean},
		{"valid ancillary padding", beforeEnd(plain.Bytes(), metadata), 1024, 4096, clean},
		{"corrupt ancillary checksum", beforeEnd(plain.Bytes(), corrupt), 1024, 4096, decodeFailed},
		{"trailing bytes", trailing, 1024, 4096, decodeFailed},
		{"animation marker", beforeEnd(plain.Bytes(), animation), 1024, 4096, mediaPolicy},
		{"pixel budget", plain.Bytes(), 1023, 4096, mediaPolicy},
		{"raster budget", plain.Bytes(), 1024, 4095, mediaPolicy},
	} {
		t.Run(tc.name, func(t *testing.T) {
			path := filepath.Join(t.TempDir(), "test.png")
			if err := os.WriteFile(path, tc.data, 0600); err != nil {
				t.Fatal(err)
			}
			got := run([]string{path, strconv.Itoa(tc.pixels), strconv.Itoa(tc.raster)})
			if got != tc.want {
				t.Fatalf("verdict %d, want %d", got, tc.want)
			}
		})
	}
}
