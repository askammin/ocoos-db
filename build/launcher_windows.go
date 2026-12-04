package main

import (
	"archive/zip"
	"crypto/sha256"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"unsafe"
)

func main() {
	if err := launch(); err != nil {
		message, _ := syscall.UTF16PtrFromString("Ocoos DB could not start.\r\n\r\n" + err.Error())
		title, _ := syscall.UTF16PtrFromString("Ocoos DB")
		box := syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW")
		box.Call(0, uintptr(unsafe.Pointer(message)), uintptr(unsafe.Pointer(title)), 0x10)
		os.Exit(1)
	}
}

func launch() error {
	executable, err := os.Executable()
	if err != nil {
		return err
	}
	hash, err := executableHash(executable)
	if err != nil {
		return err
	}
	cache, err := os.UserCacheDir()
	if err != nil {
		return err
	}
	parent := filepath.Join(cache, "Ocoos DB", "Portable")
	if err := os.MkdirAll(parent, 0700); err != nil {
		return err
	}
	destination := filepath.Join(parent, hash)
	inner := filepath.Join(destination, "Ocoos DB.exe")
	if _, err := os.Stat(inner); os.IsNotExist(err) {
		if err := install(executable, parent, destination); err != nil {
			return err
		}
	} else if err != nil {
		return err
	}
	command := exec.Command(inner, os.Args[1:]...)
	command.Dir = destination
	return command.Start()
}

func executableHash(name string) (string, error) {
	file, err := os.Open(name)
	if err != nil {
		return "", err
	}
	defer file.Close()
	hash := sha256.New()
	if _, err := io.Copy(hash, file); err != nil {
		return "", err
	}
	return fmt.Sprintf("%x", hash.Sum(nil)[:10]), nil
}

func install(executable, parent, destination string) error {
	archive, err := zip.OpenReader(executable)
	if err != nil {
		return err
	}
	defer archive.Close()
	stage, err := os.MkdirTemp(parent, ".ocoos-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(stage)
	for _, item := range archive.File {
		if !filepath.IsLocal(item.Name) || strings.Contains(item.Name, "\\") ||
			item.Mode()&os.ModeSymlink != 0 {
			return fmt.Errorf("invalid file in application archive")
		}
		output := filepath.Join(stage, filepath.FromSlash(item.Name))
		if item.FileInfo().IsDir() {
			if err := os.MkdirAll(output, 0700); err != nil {
				return err
			}
			continue
		}
		if err := extract(item, output); err != nil {
			return err
		}
	}
	if _, err := os.Stat(filepath.Join(stage, "Ocoos DB.exe")); err != nil {
		return err
	}
	if err := os.Rename(stage, destination); err != nil {
		if _, ready := os.Stat(filepath.Join(destination, "Ocoos DB.exe")); ready != nil {
			return err
		}
	}
	return nil
}

func extract(item *zip.File, output string) error {
	if err := os.MkdirAll(filepath.Dir(output), 0700); err != nil {
		return err
	}
	input, err := item.Open()
	if err != nil {
		return err
	}
	defer input.Close()
	file, err := os.OpenFile(output, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	_, copyErr := io.Copy(file, input)
	closeErr := file.Close()
	if copyErr != nil {
		return copyErr
	}
	return closeErr
}
