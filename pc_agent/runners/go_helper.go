package main

import (
	"encoding/json"
	"fmt"
	"io"
	"os"
	"strconv"
	"strings"
)

// Args 封装小智传入的工具参数，提供安全便捷的类型读取方法。
type Args map[string]any

// Context 提供当前 MCP 调用的上下文信息。
type Context struct {
	Tool         string
	DryRun       bool
	DefaultDelay int
	CacheDir     string
}

// MCP 为全局默认上下文，便于在任意辅助函数中直接读取。
var MCP Context

func init() {
	MCP = mcpLoadContext("")
}

func mcpLoadContext(toolOverride string) Context {
	tool := toolOverride
	if tool == "" {
		tool = os.Getenv("MCP_TOOL_NAME")
	}
	delay := 5
	if raw := strings.TrimSpace(os.Getenv("MCP_DEFAULT_DELAY")); raw != "" {
		if n, err := strconv.Atoi(raw); err == nil {
			delay = n
		}
	}
	return Context{
		Tool:         tool,
		DryRun:       os.Getenv("MCP_DRY_RUN") == "1",
		DefaultDelay: delay,
		CacheDir:     os.Getenv("MCP_CACHE_DIR"),
	}
}

// Raw 返回原始键值。
func (a Args) Raw(key string) (any, bool) {
	if a == nil {
		return nil, false
	}
	v, ok := a[key]
	if !ok || v == nil {
		return nil, false
	}
	return v, true
}

// String 以字符串形式读取参数，缺失时返回默认值。
func (a Args) String(key, def string) string {
	v, ok := a.Raw(key)
	if !ok {
		return def
	}
	switch t := v.(type) {
	case string:
		return t
	case fmt.Stringer:
		return t.String()
	default:
		return fmt.Sprint(t)
	}
}

// Int 以整数形式读取参数，缺失或无法解析时返回默认值。
func (a Args) Int(key string, def int) int {
	v, ok := a.Raw(key)
	if !ok {
		return def
	}
	switch t := v.(type) {
	case float64:
		return int(t)
	case int:
		return t
	case int64:
		return int(t)
	case json.Number:
		if n, err := t.Int64(); err == nil {
			return int(n)
		}
	case string:
		if n, err := strconv.Atoi(strings.TrimSpace(t)); err == nil {
			return n
		}
	}
	return def
}

// Float 以浮点数形式读取参数，缺失或无法解析时返回默认值。
func (a Args) Float(key string, def float64) float64 {
	v, ok := a.Raw(key)
	if !ok {
		return def
	}
	switch t := v.(type) {
	case float64:
		return t
	case int:
		return float64(t)
	case int64:
		return float64(t)
	case json.Number:
		if f, err := t.Float64(); err == nil {
			return f
		}
	case string:
		if f, err := strconv.ParseFloat(strings.TrimSpace(t), 64); err == nil {
			return f
		}
	}
	return def
}

// Bool 以布尔值形式读取参数，缺失或无法解析时返回默认值。
func (a Args) Bool(key string, def bool) bool {
	v, ok := a.Raw(key)
	if !ok {
		return def
	}
	switch t := v.(type) {
	case bool:
		return t
	case string:
		s := strings.ToLower(strings.TrimSpace(t))
		if s == "true" || s == "1" || s == "yes" {
			return true
		}
		if s == "false" || s == "0" || s == "no" {
			return false
		}
	case float64:
		return t != 0
	}
	return def
}

// Bind 将参数字典反序列化到强类型结构体。
func (a Args) Bind(dst any) error {
	raw, err := json.Marshal(a)
	if err != nil {
		return err
	}
	return json.Unmarshal(raw, dst)
}

func mcpReadInput() (Args, Context) {
	raw, _ := io.ReadAll(os.Stdin)
	var payload struct {
		Tool      string         `json:"tool"`
		Arguments map[string]any `json:"arguments"`
	}
	if len(strings.TrimSpace(string(raw))) > 0 {
		_ = json.Unmarshal(raw, &payload)
	}
	args := Args{}
	if payload.Arguments != nil {
		args = Args(payload.Arguments)
	} else if envRaw := strings.TrimSpace(os.Getenv("MCP_ARGS_JSON")); envRaw != "" {
		var m map[string]any
		if json.Unmarshal([]byte(envRaw), &m) == nil && m != nil {
			args = Args(m)
		}
	}
	ctx := mcpLoadContext(payload.Tool)
	MCP = ctx
	return args, ctx
}

func mcpWriteOutput(res any, err error) {
	if err != nil {
		fmt.Fprintln(os.Stderr, err.Error())
		os.Exit(1)
	}
	if res == nil {
		return
	}
	switch v := res.(type) {
	case string:
		fmt.Println(v)
	case bool, int, int8, int16, int32, int64, uint, uint8, uint16, uint32, uint64, float32, float64:
		fmt.Println(v)
	case fmt.Stringer:
		fmt.Println(v.String())
	default:
		b, mErr := json.Marshal(v)
		if mErr != nil {
			fmt.Println(v)
			return
		}
		fmt.Println(string(b))
	}
}
