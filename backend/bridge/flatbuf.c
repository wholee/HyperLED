/*
 * flatbuf.c - HyperHDR FlatBuffers framing, TCP/UNIX transport, reconnect, and keepalive.
 */

#define _GNU_SOURCE
#include "bridge.h"

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <netdb.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

static void write_le16(uint8_t *p, uint16_t v) {
    p[0] = (uint8_t)(v & 0xffU);
    p[1] = (uint8_t)((v >> 8) & 0xffU);
}

static void write_le32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xffU);
    p[1] = (uint8_t)((v >> 8) & 0xffU);
    p[2] = (uint8_t)((v >> 16) & 0xffU);
    p[3] = (uint8_t)((v >> 24) & 0xffU);
}

/*
 * Hand-rolled binary FlatBuffers encoder for HyperHDR/Hyperion's
 * `Request -> Image -> RawImage` schema (hyperion_request.fbs).
 *
 * Wire framing:
 *   [0..3]   uint32 BE : payload length = 84 + data_len (size-prefixed TCP/UNIX frame)
 *   [4..87]  84 bytes  : fixed FlatBuffers tables, vtables, and vector header (little-endian)
 *   [88..]   data_len  : raw interleaved RGB24 pixels (width * height * 3 bytes)
 *
 * Because every table size and relative offset is constant for a given
 * (width, height), this header is written once at startup (and on resize) and
 * each captured frame simply overwrites `buf + 88` in place with zero
 * serialization overhead per frame.
 *
 * FlatBuffers layout inside `h = buf + 4` (all fields little-endian):
 *   h+0..3   : root uoffset = 12 -> Request table at h+12
 *   h+4..11  : Request vtable  (vtable_sz=8, table_sz=12,
 *                               field0 command_type @ +8, field1 command @ +4)
 *   h+12..23 : Request table   (soffset_vtable=8 -> h+4,
 *                               uoffset Image=20 -> h+36,
 *                               command_type=2 [Command_Image], 3B pad)
 *   h+24..35 : Image vtable    (vtable_sz=10, table_sz=16,
 *                               field0 data_type @ +12, field1 data @ +4,
 *                               field2 duration @ +8, 2B pad)
 *   h+36..51 : Image table     (soffset_vtable=12 -> h+24,
 *                               uoffset RawImage=24 -> h+64,
 *                               duration=-1 [indefinite],
 *                               data_type=1 [ImageType_RawImage], 3B pad)
 *   h+52..63 : RawImage vtable (vtable_sz=10, table_sz=16,
 *                               field0 data @ +4, field1 width @ +8,
 *                               field2 height @ +12, 2B pad)
 *   h+64..79 : RawImage table  (soffset_vtable=12 -> h+52,
 *                               uoffset data_vec=12 -> h+80,
 *                               width, height)
 *   h+80..83 : data [ubyte] vector length = data_len (pixels follow at h+84 == buf+88)
 */
void init_flatbuf_header(uint8_t *buf, int32_t width, int32_t height, uint32_t data_len) {
    memset(buf, 0, 88);
    uint32_t total = htonl(84 + data_len);
    memcpy(buf, &total, 4);

    uint8_t *h = buf + 4;
    write_le32(h + 0, 12);                       /* root table offset -> Request @ h+12 */

    /* Request vtable (h+4..h+11) */
    write_le16(h + 4, 8);                        /* vtable size */
    write_le16(h + 6, 12);                       /* Request table size */
    write_le16(h + 8, 8);                        /* field 0: command_type at +8 (h+20) */
    write_le16(h + 10, 4);                       /* field 1: command union offset at +4 (h+16) */

    /* Request table (h+12..h+23) */
    write_le32(h + 12, 8);                       /* soffset to vtable (12 - 8 = h+4) */
    write_le32(h + 16, 20);                      /* uoffset to Image table (16 + 20 = h+36) */
    h[20] = 2;                                   /* command_type = Command_Image (2) */

    /* Image vtable (h+24..h+33, 2B pad) */
    write_le16(h + 24, 10);                      /* vtable size */
    write_le16(h + 26, 16);                      /* Image table size */
    write_le16(h + 28, 12);                      /* field 0: data_type at +12 (h+48) */
    write_le16(h + 30, 4);                       /* field 1: data union offset at +4 (h+40) */
    write_le16(h + 32, 8);                       /* field 2: duration at +8 (h+44) */

    /* Image table (h+36..h+51) */
    write_le32(h + 36, 12);                      /* soffset to vtable (36 - 12 = h+24) */
    write_le32(h + 40, 24);                      /* uoffset to RawImage table (40 + 24 = h+64) */
    write_le32(h + 44, (uint32_t)(int32_t)-1);   /* duration = -1 (persist until next frame) */
    h[48] = 1;                                   /* data_type = ImageType_RawImage (1) */

    /* RawImage vtable (h+52..h+61, 2B pad) */
    write_le16(h + 52, 10);                      /* vtable size */
    write_le16(h + 54, 16);                      /* RawImage table size */
    write_le16(h + 56, 4);                       /* field 0: data vector offset at +4 (h+68) */
    write_le16(h + 58, 8);                       /* field 1: width at +8 (h+72) */
    write_le16(h + 60, 12);                      /* field 2: height at +12 (h+76) */

    /* RawImage table (h+64..h+79) */
    write_le32(h + 64, 12);                      /* soffset to vtable (64 - 12 = h+52) */
    write_le32(h + 68, 12);                      /* uoffset to data vector (68 + 12 = h+80) */
    write_le32(h + 72, (uint32_t)width);
    write_le32(h + 76, (uint32_t)height);

    /* RawImage.data vector length (h+80..h+83); RGB24 bytes start at h+84 (buf+88) */
    write_le32(h + 80, data_len);
}

/*
 * Switch a newly connected TCP socket back to blocking mode with a bounded
 * send timeout (floor 200 ms), TCP_NODELAY (avoid Nagle buffering of small
 * frames), and TCP keepalive probes.
 */
void configure_connected_tcp_sock(int fd, int timeout_ms) {
    int fl = fcntl(fd, F_GETFL, 0);
    if (fl >= 0)
        (void)fcntl(fd, F_SETFL, fl & ~O_NONBLOCK);

    struct timeval snd_tv = {
        .tv_sec = timeout_ms / 1000,
        .tv_usec = (timeout_ms % 1000) * 1000,
    };
    if (snd_tv.tv_sec == 0 && snd_tv.tv_usec < 200000)
        snd_tv.tv_usec = 200000;
    if (setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &snd_tv, sizeof(snd_tv)) < 0)
        log_msg("TCP", "Warning: SO_SNDTIMEO failed on fd=%d: %s", fd, strerror(errno));

    int flag = 1;
    if (setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &flag, sizeof(flag)) < 0)
        log_msg("TCP", "Warning: TCP_NODELAY failed on fd=%d: %s", fd, strerror(errno));
    if (setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &flag, sizeof(flag)) < 0)
        log_msg("TCP", "Warning: SO_KEEPALIVE failed on fd=%d: %s", fd, strerror(errno));
}

static void clear_pending_connect(struct bridge_ctx *ctx) {
    if (ctx->sock_connecting >= 0) {
        close(ctx->sock_connecting);
        ctx->sock_connecting = -1;
    }
    if (ctx->connect_res) {
        freeaddrinfo(ctx->connect_res);
        ctx->connect_res = NULL;
    }
    ctx->connect_rp = NULL;
    ctx->connect_start_ns = 0;
}

static int connect_flatbuf_unix(const char *unix_sock) {
    struct sockaddr_un addr;
    if (strlen(unix_sock) >= sizeof(addr.sun_path)) {
        log_msg("UNIX", "FlatBuffers UNIX socket path too long: %s", unix_sock);
        return -1;
    }

    log_msg("UNIX", "Connecting to FlatBuffers server UNIX socket '%s'...", unix_sock);

    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) {
        log_msg("UNIX", "socket(AF_UNIX) failed: %s", strerror(errno));
        return -1;
    }

    struct timeval snd_tv = { .tv_sec = 2, .tv_usec = 0 };
    if (setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &snd_tv, sizeof(snd_tv)) < 0)
        log_msg("UNIX", "Warning: SO_SNDTIMEO failed on fd=%d: %s", fd, strerror(errno));

    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", unix_sock);

    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) == 0) {
        log_msg("UNIX", "Connected to FlatBuffers server at '%s' (fd=%d)", unix_sock, fd);
        return fd;
    }

    log_msg("UNIX", "Connect to '%s' failed: %s", unix_sock, strerror(errno));
    close(fd);
    return -1;
}

static void format_addrinfo(const struct addrinfo *rp, char *addr_buf, size_t addr_len,
                            char *serv_buf, size_t serv_len, const char **fam_out) {
    snprintf(addr_buf, addr_len, "?");
    snprintf(serv_buf, serv_len, "?");
    getnameinfo(rp->ai_addr, rp->ai_addrlen,
                addr_buf, (socklen_t)addr_len,
                serv_buf, (socklen_t)serv_len,
                NI_NUMERICHOST | NI_NUMERICSERV);
    *fam_out = rp->ai_family == AF_INET6 ? "IPv6" :
               rp->ai_family == AF_INET  ? "IPv4" : "IP";
}

/*
 * Blocking TCP connect used once when entering a capture source (before the
 * frame loop starts). Iterates all resolved IPv4/IPv6 addresses with a
 * per-address poll(POLLOUT) timeout of connect_timeout_ms.
 */
static int connect_flatbuf_tcp_blocking(const char *host, int port, int connect_timeout_ms) {
    char port_str[16];
    snprintf(port_str, sizeof(port_str), "%d", port);

    log_msg("TCP", "Resolving FlatBuffers server endpoint %s:%d (timeout=%dms)...",
            host, port, connect_timeout_ms);

    struct addrinfo hints = {
        .ai_family = AF_UNSPEC,
        .ai_socktype = SOCK_STREAM,
    };
    struct addrinfo *res = NULL;
    int gai_err = getaddrinfo(host, port_str, &hints, &res);
    if (gai_err != 0) {
        log_msg("TCP", "getaddrinfo(%s:%d) failed: %s", host, port, gai_strerror(gai_err));
        return -1;
    }

    int fd = -1;
    for (struct addrinfo *rp = res; rp != NULL; rp = rp->ai_next) {
        char addr_buf[NI_MAXHOST];
        char serv_buf[NI_MAXSERV];
        const char *fam;
        format_addrinfo(rp, addr_buf, sizeof(addr_buf), serv_buf, sizeof(serv_buf), &fam);

        log_msg("TCP", "Connecting to FlatBuffers server (%s [%s]:%s, timeout=%dms)...",
                fam, addr_buf, serv_buf, connect_timeout_ms);

        fd = socket(rp->ai_family, rp->ai_socktype | SOCK_NONBLOCK | SOCK_CLOEXEC, rp->ai_protocol);
        if (fd < 0) {
            log_msg("TCP", "socket() failed for [%s]:%s: %s", addr_buf, serv_buf, strerror(errno));
            continue;
        }

        int rc = connect(fd, rp->ai_addr, rp->ai_addrlen);
        if (rc < 0 && errno != EINPROGRESS) {
            log_msg("TCP", "Connect to [%s]:%s failed: %s", addr_buf, serv_buf, strerror(errno));
            close(fd);
            fd = -1;
            continue;
        }

        if (rc < 0) {
            struct pollfd pfd = { .fd = fd, .events = POLLOUT };
            int poll_rc = poll(&pfd, 1, connect_timeout_ms);
            if (poll_rc == 0) {
                log_msg("TCP", "Connect to [%s]:%s timed out after %dms",
                        addr_buf, serv_buf, connect_timeout_ms);
                close(fd);
                fd = -1;
                continue;
            }
            if (poll_rc < 0) {
                log_msg("TCP", "poll() failed connecting to [%s]:%s: %s",
                        addr_buf, serv_buf, strerror(errno));
                close(fd);
                fd = -1;
                continue;
            }
            int so_err = 0;
            socklen_t so_len = sizeof(so_err);
            if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &so_err, &so_len) < 0 || so_err != 0) {
                log_msg("TCP", "Connect to [%s]:%s failed: %s",
                        addr_buf, serv_buf, strerror(so_err ? so_err : errno));
                close(fd);
                fd = -1;
                continue;
            }
        }

        configure_connected_tcp_sock(fd, connect_timeout_ms);
        log_msg("TCP", "Connected to FlatBuffers server at [%s]:%s (fd=%d)",
                addr_buf, serv_buf, fd);
        break;
    }

    freeaddrinfo(res);
    return fd;
}

/*
 * Advance the non-blocking runtime TCP reconnect state machine to the next
 * candidate addrinfo entry without stalling the PipeWire/capture event loop.
 */
static void start_async_tcp_attempt(struct bridge_ctx *ctx, uint64_t now) {
    while (ctx->connect_rp != NULL) {
        struct addrinfo *rp = ctx->connect_rp;
        ctx->connect_rp = rp->ai_next;

        char addr_buf[NI_MAXHOST];
        char serv_buf[NI_MAXSERV];
        const char *fam;
        format_addrinfo(rp, addr_buf, sizeof(addr_buf), serv_buf, sizeof(serv_buf), &fam);

        int fd = socket(rp->ai_family, rp->ai_socktype | SOCK_NONBLOCK | SOCK_CLOEXEC, rp->ai_protocol);
        if (fd < 0) {
            log_msg("TCP", "socket() failed for [%s]:%s: %s", addr_buf, serv_buf, strerror(errno));
            continue;
        }

        int rc = connect(fd, rp->ai_addr, rp->ai_addrlen);
        if (rc == 0) {
            configure_connected_tcp_sock(fd, ctx->runtime_connect_timeout_ms);
            log_msg("TCP", "Connected to FlatBuffers server at [%s]:%s (fd=%d)",
                    addr_buf, serv_buf, fd);
            ctx->sock = fd;
            clear_pending_connect(ctx);
            return;
        }

        if (errno == EINPROGRESS) {
            log_msg("TCP", "Connecting (async) to FlatBuffers server (%s [%s]:%s, timeout=%dms)...",
                    fam, addr_buf, serv_buf, ctx->runtime_connect_timeout_ms);
            ctx->sock_connecting = fd;
            ctx->connect_start_ns = now;
            return;
        }

        log_msg("TCP", "Connect to [%s]:%s failed: %s", addr_buf, serv_buf, strerror(errno));
        close(fd);
    }

    clear_pending_connect(ctx);
}

/*
 * Non-blocking poll of an in-flight TCP connect attempt. Completes the
 * connection on POLLOUT with SO_ERROR==0, or advances to the next addrinfo
 * entry on error or after runtime_connect_timeout_ms.
 */
static void poll_async_tcp_connect(struct bridge_ctx *ctx, uint64_t now) {
    if (ctx->sock_connecting < 0)
        return;

    struct pollfd pfd = { .fd = ctx->sock_connecting, .events = POLLOUT };
    int rc = poll(&pfd, 1, 0);
    if (rc > 0 && (pfd.revents & (POLLOUT | POLLERR | POLLHUP))) {
        int so_err = 0;
        socklen_t so_len = sizeof(so_err);
        if (getsockopt(ctx->sock_connecting, SOL_SOCKET, SO_ERROR, &so_err, &so_len) == 0 &&
            so_err == 0) {
            int fd = ctx->sock_connecting;
            ctx->sock_connecting = -1;
            configure_connected_tcp_sock(fd, ctx->runtime_connect_timeout_ms);
            log_msg("TCP", "Connected to FlatBuffers server (fd=%d)", fd);
            ctx->sock = fd;
            clear_pending_connect(ctx);
            return;
        }
        log_msg("TCP", "Async connect failed: %s", strerror(so_err ? so_err : errno));
        close(ctx->sock_connecting);
        ctx->sock_connecting = -1;
        start_async_tcp_attempt(ctx, now);
        return;
    }

    uint64_t timeout_ns = (uint64_t)ctx->runtime_connect_timeout_ms * 1000000ULL;
    if ((now - ctx->connect_start_ns) >= timeout_ns) {
        log_msg("TCP", "Async connect timed out after %dms", ctx->runtime_connect_timeout_ms);
        close(ctx->sock_connecting);
        ctx->sock_connecting = -1;
        start_async_tcp_attempt(ctx, now);
    }
}

int connect_flatbuf_startup(const struct bridge_ctx *ctx) {
    if (ctx->unix_sock[0] != '\0')
        return connect_flatbuf_unix(ctx->unix_sock);
    return connect_flatbuf_tcp_blocking(ctx->host, ctx->port, ctx->startup_connect_timeout_ms);
}

/*
 * Non-blocking drain of HyperHDR's FlatBuffers Reply packets.
 * Draining replies prevents the kernel receive buffer from filling up and
 * detects server disconnects (EOF / socket error) before the next send.
 * Printable ASCII substrings (e.g. FlatBuffers error messages) are extracted
 * and logged for diagnostics.
 */
int check_flatbuf_rx(struct bridge_ctx *ctx) {
    if (ctx->sock < 0)
        return -1;
    uint8_t rx_buf[512];
    for (;;) {
        ssize_t n = recv(ctx->sock, rx_buf, sizeof(rx_buf), MSG_DONTWAIT);
        if (n == 0) {
            log_msg("CONN", "FlatBuffers server closed the connection (EOF on fd=%d)", ctx->sock);
            return -1;
        }
        if (n < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)
                return 0;
            log_msg("CONN", "FlatBuffers server socket read error on fd=%d: %s", ctx->sock, strerror(errno));
            return -1;
        }

        ctx->stat_replies++;

        char ascii[256];
        size_t a_len = 0;
        for (ssize_t i = 0; i < n && a_len + 1 < sizeof(ascii); i++) {
            uint8_t c = rx_buf[i];
            if (c >= 32 && c <= 126)
                ascii[a_len++] = (char)c;
            else if (a_len > 0 && ascii[a_len - 1] != ' ')
                ascii[a_len++] = ' ';
        }
        while (a_len > 0 && ascii[a_len - 1] == ' ')
            a_len--;
        ascii[a_len] = '\0';

        if (a_len >= 4) {
            log_msg("CONN", "FlatBuffers server reply (%zd bytes): \"%s\"", n, ascii);
        } else if (ctx->verbose || ctx->stat_replies == 1) {
            log_msg("CONN", "FlatBuffers server ACK reply (%zd bytes)", n);
        }
    }
}

int send_all(int fd, const uint8_t *buf, size_t len) {
    if (fd < 0)
        return -1;
    size_t sent = 0;
    while (sent < len) {
        ssize_t n = send(fd, buf + sent, len - sent, MSG_NOSIGNAL);
        if (n <= 0) {
            if (n < 0 && errno == EINTR)
                continue;
            log_msg("CONN", "FlatBuffers server send() failed after %zu/%zu bytes on fd=%d: %s",
                    sent, len, fd,
                    n == 0 ? "connection closed" :
                    (errno == EAGAIN || errno == EWOULDBLOCK) ? "send timed out" : strerror(errno));
            return -1;
        }
        sent += (size_t)n;
    }
    return 0;
}

void drop_flatbuf_sock(struct bridge_ctx *ctx) {
    clear_pending_connect(ctx);
    if (ctx->sock >= 0) {
        log_msg("CONN", "Closing FlatBuffers server socket fd=%d", ctx->sock);
        close(ctx->sock);
        ctx->sock = -1;
    }
}

void log_first_tx_frame(struct bridge_ctx *ctx) {
    if (!ctx->logged_first_tx) {
        ctx->logged_first_tx = 1;
        size_t mid = (((size_t)ctx->out_h / 2) * (size_t)ctx->out_w + ((size_t)ctx->out_w / 2)) * 3;
        const uint8_t *rgb = ctx->packet + 88 + mid;
        log_msg("CONN", "First FlatBuffers frame sent to server (%zu bytes, %dx%d RGB24, center_rgb=(%u,%u,%u))",
                ctx->packet_size, ctx->out_w, ctx->out_h, rgb[0], rgb[1], rgb[2]);
    } else if (ctx->verbose) {
        log_msg("FRAME", "Sent %zu-byte FlatBuffers frame", ctx->packet_size);
    }
}

void maybe_log_stats(struct bridge_ctx *ctx, uint64_t now) {
    if (ctx->last_stats_ns == 0) {
        ctx->last_stats_ns = now;
        return;
    }
    if (now - ctx->last_stats_ns >= 5000000000ULL) {
        log_msg("STATS", "5s summary: rx=%" PRIu64 " skipped_fps=%" PRIu64
                " processed_ok=%" PRIu64 " fail=%" PRIu64
                " sent=%" PRIu64 " keepalive=%" PRIu64
                " server_replies=%" PRIu64,
                ctx->stat_rx, ctx->stat_skipped, ctx->stat_ok,
                ctx->stat_fail, ctx->stat_sent, ctx->stat_keepalive,
                ctx->stat_replies);
        ctx->stat_rx = 0;
        ctx->stat_skipped = 0;
        ctx->stat_ok = 0;
        ctx->stat_fail = 0;
        ctx->stat_sent = 0;
        ctx->stat_keepalive = 0;
        ctx->stat_replies = 0;
        ctx->last_stats_ns = now;
    }
}

/*
 * Ensure a FlatBuffers transport connection exists without blocking the frame
 * loop: polls any in-flight async TCP connect, enforces a 2-second backoff
 * between new attempts, and initiates either a UNIX connect or an async
 * multi-address TCP connect.
 */
void ensure_flatbuf_connected(struct bridge_ctx *ctx, uint64_t now) {
    if (ctx->paused || ctx->sock >= 0)
        return;

    if (ctx->sock_connecting >= 0) {
        poll_async_tcp_connect(ctx, now);
        return;
    }

    if (ctx->last_reconnect_ns != 0 && (now - ctx->last_reconnect_ns) < 2000000000ULL)
        return;

    ctx->last_reconnect_ns = now;

    if (ctx->unix_sock[0] != '\0') {
        ctx->sock = connect_flatbuf_unix(ctx->unix_sock);
        return;
    }

    char port_str[16];
    snprintf(port_str, sizeof(port_str), "%d", ctx->port);

    struct addrinfo hints = {
        .ai_family = AF_UNSPEC,
        .ai_socktype = SOCK_STREAM,
    };
    struct in6_addr addr6;
    struct in_addr addr4;
    if (inet_pton(AF_INET, ctx->host, &addr4) == 1 ||
        inet_pton(AF_INET6, ctx->host, &addr6) == 1) {
        hints.ai_flags = AI_NUMERICHOST;
    }

    int gai_err = getaddrinfo(ctx->host, port_str, &hints, &ctx->connect_res);
    if (gai_err != 0) {
        log_msg("TCP", "getaddrinfo(%s:%d) failed: %s", ctx->host, ctx->port, gai_strerror(gai_err));
        return;
    }

    ctx->connect_rp = ctx->connect_res;
    start_async_tcp_attempt(ctx, now);
}

/*
 * Periodic 1 Hz connection health & keepalive handler:
 *   - If no capture source has been active for >= 3s, drops the FlatBuffers
 *     connection and clears has_valid_frame so HyperHDR releases priority and
 *     LEDs do not stay frozen on a stale image.
 *   - Otherwise ensures the connection is alive, drains server replies, and
 *     re-sends the last valid frame if >= 1s has elapsed since the last TX so
 *     HyperHDR's FlatBuffers source does not time out during static screens.
 */
void process_keepalive_tick(struct bridge_ctx *ctx, uint64_t now) {
    if (ctx->paused)
        return;

    if (ctx->active_source == CAPTURE_NONE) {
        if (ctx->capture_inactive_since_ns == 0)
            ctx->capture_inactive_since_ns = now;
        if ((now - ctx->capture_inactive_since_ns) >= 3000000000ULL) {
            if (ctx->has_valid_frame || ctx->sock >= 0) {
                log_msg("CONN", "No active capture source for 3s; releasing FlatBuffers connection so LEDs do not stay frozen");
                ctx->has_valid_frame = 0;
                drop_flatbuf_sock(ctx);
            }
            return;
        }
    } else {
        ctx->capture_inactive_since_ns = 0;
    }

    ensure_flatbuf_connected(ctx, now);
    if (ctx->sock < 0)
        return;

    if (check_flatbuf_rx(ctx) < 0) {
        drop_flatbuf_sock(ctx);
        return;
    }

    if (ctx->has_valid_frame &&
        (ctx->last_tx_ns == 0 || (now - ctx->last_tx_ns) >= 1000000000ULL)) {
        if (send_all(ctx->sock, ctx->packet, ctx->packet_size) < 0) {
            drop_flatbuf_sock(ctx);
            return;
        }
        ctx->last_tx_ns = now;
        ctx->stat_sent++;
        ctx->stat_keepalive++;
        if (ctx->verbose)
            log_msg("CONN", "Sent keepalive frame (%zu bytes)", ctx->packet_size);
    }

    maybe_log_stats(ctx, now);
}

/*
 * PipeWire 1 Hz timer callback. In Wayland Portal mode (where the main
 * PipeWire registry is not attached), also polls for Gamescope starting up,
 * the Wayland desktop compositor exiting, or the portal D-Bus session closing.
 */
void on_keepalive_timer(void *data, uint64_t expirations) {
    (void)expirations;
    struct bridge_ctx *ctx = data;
    if (!running) {
        pw_main_loop_quit(ctx->loop);
        return;
    }

    if (ctx->active_source == CAPTURE_PORTAL) {
        if (gamescope_socket_exists()) {
            log_msg("PW", "Gamescope detected while in Wayland portal capture; switching back to Gamescope...");
            pw_main_loop_quit(ctx->loop);
            return;
        }
        if (!wayland_desktop_socket_exists()) {
            log_msg("PORTAL", "Wayland desktop compositor exited; closing portal capture...");
            pw_main_loop_quit(ctx->loop);
            return;
        }
        if (ctx->portal.bus) {
            while (sd_bus_process(ctx->portal.bus, NULL) > 0) {
            }
            if (sd_bus_is_open(ctx->portal.bus) <= 0) {
                log_msg("PORTAL", "Portal D-Bus connection closed; stopping portal capture...");
                pw_main_loop_quit(ctx->loop);
                return;
            }
        }
    }

    if ((ctx->active_source == CAPTURE_GAMESCOPE || ctx->active_source == CAPTURE_PORTAL) &&
        ctx->has_format && !ctx->pw_has_explicit_transfer) {
        enum hdr_transfer probed = kms_probe_any_hdr_transfer();
        if (probed != ctx->detected_hdr) {
            ctx->detected_hdr = probed;
            log_msg("HDR", "DRM HDR metadata fallback changed -> %s",
                    probed == HDR_TRANSFER_PQ ? "PQ" : (probed == HDR_TRANSFER_HLG ? "HLG" : "SDR"));
        }
    }

    process_keepalive_tick(ctx, now_monotonic_ns());
}
