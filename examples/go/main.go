// Command tubepull downloads videos or MP3s with the TubePull Developer API.
//
// It queues each URL with POST /video/download, polls GET /video/status with
// backoff until the job is done, then streams the signed download_url to disk.
// Standard library only.
//
//	export TUBEPULL_API_KEY="tp_live_..."
//	go run . [-format audio] [-quality 720] [-out downloads] URL [URL ...]
//
// Stops the batch on 402, retries 429 after Retry-After, skips unsupported or
// failed URLs, and exits 1 if anything did not download.
package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"time"
)

var (
	apiBase    = envOr("TUBEPULL_API_BASE", "https://tubepull.com/api/v1")
	httpClient = &http.Client{Timeout: 30 * time.Second}
	qualities  = []string{"best", "2160", "1440", "1080", "720", "480", "360"}
	extensions = map[string]string{"video/mp4": ".mp4", "audio/mpeg": ".mp3", "audio/mp4": ".m4a"}
)

// APIError carries the HTTP status and the API's machine-readable error code.
type APIError struct {
	HTTPStatus int
	Code       string
	Message    string
}

func (e *APIError) Error() string { return fmt.Sprintf("%d %s: %s", e.HTTPStatus, e.Code, e.Message) }

type envelope struct {
	Success bool            `json:"success"`
	Data    json.RawMessage `json:"data"`
	Error   struct {
		Code    string `json:"code"`
		Message string `json:"message"`
	} `json:"error"`
}

type queuedJob struct {
	RequestToken string  `json:"request_token"`
	Status       string  `json:"status"`
	Platform     string  `json:"platform"`
	VideoID      *string `json:"video_id"`
	Format       string  `json:"format"`
	Quality      string  `json:"quality"`
	Overage      bool    `json:"overage"`
}

type jobStatus struct {
	Status        string  `json:"status"`
	RequestToken  string  `json:"request_token"`
	VideoID       *string `json:"video_id"`
	DownloadURL   string  `json:"download_url"`
	ExpiresIn     int     `json:"expires_in"`
	FileSizeBytes int64   `json:"file_size_bytes"`
	FileMime      *string `json:"file_mime"`
	Error         string  `json:"error"`
	Message       string  `json:"message"`
}

type Client struct {
	key          string
	pollInterval time.Duration
}

// call sends one API request, unwraps the envelope into out, and retries 429
// (honouring Retry-After) and enqueue_failed with exponential backoff.
func (c *Client) call(method, path string, body any, out any) error {
	var payload []byte
	if body != nil {
		var err error
		if payload, err = json.Marshal(body); err != nil {
			return err
		}
	}
	const maxRetries = 4
	for attempt := 0; ; attempt++ {
		req, err := http.NewRequest(method, apiBase+path, bytes.NewReader(payload))
		if err != nil {
			return err
		}
		req.Header.Set("Authorization", "Bearer "+c.key)
		req.Header.Set("Content-Type", "application/json")

		resp, err := httpClient.Do(req)
		if err != nil {
			return err
		}
		raw, err := io.ReadAll(resp.Body)
		resp.Body.Close()
		if err != nil {
			return err
		}

		var env envelope
		if json.Unmarshal(raw, &env) != nil {
			env.Error.Code, env.Error.Message = "bad_gateway", resp.Status
		}
		if env.Success {
			return json.Unmarshal(env.Data, out)
		}

		code := env.Error.Code
		retryable := resp.StatusCode == http.StatusTooManyRequests || code == "enqueue_failed" || code == "bad_gateway"
		if retryable && attempt < maxRetries {
			wait := 5 * (1 << attempt)
			if s, err := strconv.Atoi(resp.Header.Get("Retry-After")); err == nil && s > 0 {
				wait = s
			}
			fmt.Printf("  %s: waiting %ds before retry\n", code, wait)
			time.Sleep(time.Duration(wait) * time.Second)
			continue
		}
		return &APIError{HTTPStatus: resp.StatusCode, Code: code, Message: env.Error.Message}
	}
}

func (c *Client) QueueDownload(videoURL, format, quality string) (string, error) {
	var job queuedJob
	err := c.call(http.MethodPost, "/video/download",
		map[string]string{"url": videoURL, "format": format, "quality": quality}, &job)
	return job.RequestToken, err
}

// WaitForFile polls /video/status with backoff. Every poll counts toward the hourly limit.
func (c *Client) WaitForFile(token string, timeout time.Duration) (*jobStatus, error) {
	delay, deadline := c.pollInterval, time.Now().Add(timeout)
	for time.Now().Before(deadline) {
		var st jobStatus
		if err := c.call(http.MethodGet, "/video/status?token="+url.QueryEscape(token), nil, &st); err != nil {
			return nil, err
		}
		switch st.Status {
		case "done":
			return &st, nil
		case "failed":
			return nil, &APIError{HTTPStatus: 200, Code: st.Error, Message: st.Message}
		}
		time.Sleep(delay)
		delay = min(delay*2, 60*time.Second)
	}
	return nil, fmt.Errorf("job %s still running after %s", token, timeout)
}

// SaveFile streams the signed link to disk. The link is pre-signed: no auth header.
func SaveFile(job *jobStatus, dir string) (string, error) {
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return "", err
	}
	ext := ".bin"
	if job.FileMime != nil {
		if e, ok := extensions[*job.FileMime]; ok {
			ext = e
		}
	}
	target := filepath.Join(dir, job.RequestToken+ext)
	partial := target + ".part"

	resp, err := (&http.Client{Timeout: 10 * time.Minute}).Get(job.DownloadURL)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("file fetch failed: HTTP %d", resp.StatusCode)
	}

	f, err := os.Create(partial)
	if err != nil {
		return "", err
	}
	n, err := io.Copy(f, resp.Body)
	if cerr := f.Close(); err == nil {
		err = cerr
	}
	if err == nil && job.FileSizeBytes > 0 && n != job.FileSizeBytes {
		err = fmt.Errorf("size mismatch: got %d, expected %d", n, job.FileSizeBytes)
	}
	if err != nil {
		os.Remove(partial)
		return "", err
	}
	return target, os.Rename(partial, target)
}

func (c *Client) Download(videoURL, format, quality, dir string) (string, error) {
	token, err := c.QueueDownload(videoURL, format, quality)
	if err != nil {
		return "", err
	}
	fmt.Printf("queued %s -> %s\n", videoURL, token)
	job, err := c.WaitForFile(token, 15*time.Minute)
	if err != nil {
		return "", err
	}
	path, err := SaveFile(job, dir)
	if err != nil {
		return "", err
	}
	fmt.Printf("saved %s (%d bytes)\n", path, job.FileSizeBytes)
	return path, nil
}

func envOr(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

func main() {
	format := flag.String("format", "video", "video (MP4) or audio (MP3)")
	quality := flag.String("quality", "best", "best, 2160, 1440, 1080, 720, 480 or 360")
	out := flag.String("out", "downloads", "output directory")
	flag.Parse()

	if flag.NArg() == 0 || (*format != "video" && *format != "audio") || !slices.Contains(qualities, *quality) {
		fmt.Fprintln(os.Stderr, "usage: go run . [-format video|audio] [-quality "+strings.Join(qualities, "|")+"] [-out DIR] URL [URL ...]")
		os.Exit(2)
	}
	key := os.Getenv("TUBEPULL_API_KEY")
	if key == "" {
		fmt.Fprintln(os.Stderr, "Set TUBEPULL_API_KEY (get a key at https://tubepull.com/developers)")
		os.Exit(2)
	}
	interval, err := strconv.ParseFloat(envOr("TUBEPULL_POLL_INTERVAL", "5"), 64)
	if err != nil || interval <= 0 {
		interval = 5
	}
	client := &Client{key: key, pollInterval: time.Duration(interval * float64(time.Second))}

	failures := 0
	for _, u := range flag.Args() {
		if _, err := client.Download(u, *format, *quality, *out); err != nil {
			failures++
			var apiErr *APIError
			if errors.As(err, &apiErr) && apiErr.HTTPStatus == http.StatusPaymentRequired {
				fmt.Printf("out of credits or at your overage cap: %v\n", err)
				break
			}
			fmt.Printf("skipped %s: %v\n", u, err)
		}
	}
	if failures > 0 {
		os.Exit(1)
	}
}
