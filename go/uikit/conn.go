package uikit

import (
	"bufio"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"sync"
	"time"
)

const (
	maxMessage   = 1 << 20 // bytes of one message from a renderer
	queueLength  = 1024    // messages waiting for a slow renderer before it is dropped
	writeTimeout = 30 * time.Second
	helloTimeout = 10 * time.Second

	opText  = 1
	opClose = 8
	opPing  = 9
	opPong  = 10
)

var errClosed = errors.New("connection closed")

// conn is one renderer. Everything sent goes through out, so a slow renderer never blocks the application.
type conn struct {
	app      *App
	req      *http.Request
	net      net.Conn
	in       *bufio.Reader
	out      chan []byte
	done     chan struct{}
	once     sync.Once
	client   string // Event.Client
	renderer string // set by hello, before the connection is registered
	lang     string
}

func frame(op byte, data []byte) []byte {
	out := []byte{0x80 | op}
	switch n := len(data); {
	case n < 126:
		out = append(out, byte(n))
	case n < 1<<16:
		out = binary.BigEndian.AppendUint16(append(out, 126), uint16(n))
	default:
		out = binary.BigEndian.AppendUint64(append(out, 127), uint64(n))
	}
	return append(out, data...)
}

// textFrame panics only for values JSON does not know; everything from outside went through normal().
func textFrame(msg any) []byte {
	raw, err := json.Marshal(msg)
	if err != nil {
		panic(err)
	}
	return frame(opText, raw)
}

func errorFrame(code, text string) []byte {
	return textFrame(object{"type": "error", "code": code, "message": text})
}

// send never blocks. A renderer that is too far behind is dropped; it reconnects and gets a fresh init.
func (c *conn) send(f []byte) {
	select {
	case <-c.done:
	case c.out <- f:
	default:
		c.app.log.Warn("uikit: renderer too slow, connection dropped")
		c.end()
	}
}

func (c *conn) end() {
	c.once.Do(func() {
		close(c.done)
		c.net.Close()
	})
}

func (c *conn) allowed() bool { return c.app.allow == nil || c.app.allow(c.req) }

// writeLoop ends the connection after a close frame, a write error or when Allow says no.
func (c *conn) writeLoop() {
	defer c.end()
	for {
		select {
		case <-c.done:
			return
		case f := <-c.out:
			last := f[0] == 0x80|opClose
			if !last && !c.allowed() {
				f = append(errorFrame("logged_out", "login ended"), frame(opClose, nil)...)
				last = true
			}
			c.net.SetWriteDeadline(time.Now().Add(writeTimeout))
			if _, err := c.net.Write(f); err != nil || last {
				return
			}
		}
	}
}

// read returns the next text message; pings are answered on the way.
func (c *conn) read() ([]byte, error) {
	var msg []byte
	started := false
	for {
		var head [2]byte
		if _, err := io.ReadFull(c.in, head[:]); err != nil {
			return nil, err
		}
		fin, op, size := head[0]&0x80 != 0, head[0]&0x0f, uint64(head[1]&0x7f)
		if head[0]&0x70 != 0 || head[1]&0x80 == 0 { // extension bits, or not masked
			return nil, errors.New("invalid websocket frame")
		}
		if op >= opClose && (!fin || size > 125) {
			return nil, errors.New("invalid websocket control frame")
		}
		var ext [8]byte
		switch size {
		case 126:
			if _, err := io.ReadFull(c.in, ext[6:]); err != nil {
				return nil, err
			}
			size = binary.BigEndian.Uint64(ext[:])
		case 127:
			if _, err := io.ReadFull(c.in, ext[:]); err != nil {
				return nil, err
			}
			size = binary.BigEndian.Uint64(ext[:])
		}
		if size > maxMessage || uint64(len(msg))+size > maxMessage {
			return nil, errors.New("message too large")
		}
		data := make([]byte, 4+size)
		if _, err := io.ReadFull(c.in, data); err != nil {
			return nil, err
		}
		mask, data := data[:4], data[4:]
		for i := range data {
			data[i] ^= mask[i%4]
		}
		switch op {
		case opPing:
			c.send(frame(opPong, data))
			continue
		case opPong:
			continue
		case opClose:
			return nil, errClosed
		case opText:
			if started {
				return nil, errors.New("invalid websocket fragment")
			}
			started = true
		case 0:
			if !started {
				return nil, errors.New("invalid websocket fragment")
			}
		default:
			return nil, &protocolError{"bad_message", "only text messages are supported"}
		}
		if msg = append(msg, data...); fin {
			return msg, nil
		}
	}
}
