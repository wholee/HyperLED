/*
 * ctl.c - Unix domain control socket (STATUS / PAUSE / RESUME / QUIT) and runtime config.
 */

#define _GNU_SOURCE
#include "bridge.h"

#include <errno.h>
#include <inttypes.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <unistd.h>

void resolve_ctl_path(const char *override, char *buf, size_t len) {
    if (override && *override) {
        snprintf(buf, len, "%s", override);
        return;
    }
    const char *env_sock = getenv("FLATBUF_CTL_SOCK");
    if (env_sock && *env_sock) {
        snprintf(buf, len, "%s", env_sock);
        return;
    }
    const char *runtime_dir = getenv("XDG_RUNTIME_DIR");
    if (runtime_dir && *runtime_dir)
        snprintf(buf, len, "%s/%s", runtime_dir, DEFAULT_SOCK_NAME);
    else
        snprintf(buf, len, "/tmp/%s", DEFAULT_SOCK_NAME);
}

/*
 * Create and bind the non-blocking AF_UNIX control socket.
 * Probes first with connect() so a live instance is never clobbered; only a
 * stale socket file left by a crashed process is unlinked.
 */
int create_ctl_socket(const char *path) {
    struct sockaddr_un addr;
    if (strlen(path) >= sizeof(addr.sun_path)) {
        log_msg("CTL", "Control socket path too long: %s", path);
        return -1;
    }

    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", path);

    int probe = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (probe >= 0) {
        if (connect(probe, (struct sockaddr *)&addr, sizeof(addr)) == 0) {
            close(probe);
            log_msg("CTL", "Another instance is already listening on %s", path);
            return -EADDRINUSE;
        }
        close(probe);
    }

    unlink(path);

    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0) {
        log_msg("CTL", "socket(AF_UNIX) failed: %s", strerror(errno));
        return -1;
    }

    if (bind(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        log_msg("CTL", "bind(%s) failed: %s", path, strerror(errno));
        close(fd);
        return -1;
    }

    if (listen(fd, 4) < 0) {
        log_msg("CTL", "listen(%s) failed: %s", path, strerror(errno));
        close(fd);
        unlink(path);
        return -1;
    }

    return fd;
}

/*
 * Client helper used by -S / -P / -R / -q modes: connects to the running
 * daemon's control socket, sends a single command line, and waits up to 5s
 * for an "OK..." reply.
 */
int send_ctl_command(const char *path, const char *cmd_str, const char *ok_log) {
    struct sockaddr_un addr;
    if (strlen(path) >= sizeof(addr.sun_path)) {
        fprintf(stderr, "Control socket path too long: %s\n", path);
        return 1;
    }

    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) {
        perror("socket");
        return 1;
    }

    struct timeval tv = { .tv_sec = 5, .tv_usec = 0 };
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s", path);

    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        fprintf(stderr, "Bridge not running at %s: %s\n", path, strerror(errno));
        close(fd);
        return 1;
    }

    size_t cmd_len = strlen(cmd_str);
    if (send(fd, cmd_str, cmd_len, MSG_NOSIGNAL) < 0) {
        perror("send");
        close(fd);
        return 1;
    }

    char reply[512] = {0};
    ssize_t n = recv(fd, reply, sizeof(reply) - 1, 0);
    close(fd);

    if (n > 0 && strncasecmp(reply, "OK", 2) == 0) {
        if (ok_log) {
            log_msg("CTL", "%s", ok_log);
        } else {
            printf("%s", reply);
            fflush(stdout);
        }
        return 0;
    }

    fprintf(stderr, "Unexpected reply from bridge: %s\n",
            n > 0 ? reply : (n == 0 ? "EOF" : strerror(errno)));
    return 1;
}

/*
 * Validate and hot-apply runtime configuration received via RESUME.
 * If output dimensions change, reallocates the FlatBuffers packet buffer,
 * RGBA readback buffer, and EGL FBO texture, and nearest-neighbor resamples
 * the last valid frame so keepalive packets remain valid across the resize.
 */
static int apply_runtime_config(struct bridge_ctx *ctx, const char *host,
                                int port, int width, int height, int fps,
                                const char *unix_sock,
                                int startup_timeout_ms, int runtime_timeout_ms,
                                uint64_t focus_appid, int desktop_capture,
                                int portal_capture, int *appid_changed_out) {
    if (port < 1 || port > 65535 || width < 1 || width > 3840 ||
        height < 1 || height > 2160 || fps < 0 || fps > 240 ||
        startup_timeout_ms < 1 || startup_timeout_ms > 60000 ||
        runtime_timeout_ms < 1 || runtime_timeout_ms > 60000 ||
        focus_appid > (uint64_t)INT64_MAX ||
        (desktop_capture != 0 && desktop_capture != 1) ||
        (portal_capture != 0 && portal_capture != 1)) {
        return -1;
    }

    if (unix_sock && strlen(unix_sock) >= sizeof(ctx->unix_sock))
        return -1;

    int size_changed = (width != ctx->out_w || height != ctx->out_h);
    if (size_changed) {
        size_t out_bytes = (size_t)width * (size_t)height * 3;
        uint8_t *new_pkt = calloc(1, 88 + out_bytes);
        uint8_t *new_rgba = malloc((size_t)width * (size_t)height * 4);
        uint8_t *new_prev = malloc(out_bytes);
        if (!new_pkt || !new_rgba || !new_prev) {
            free(new_pkt);
            free(new_rgba);
            free(new_prev);
            return -1;
        }
        if (ctx->egl.ready && resize_egl_fbo(&ctx->egl, width, height) < 0) {
            free(new_pkt);
            free(new_rgba);
            free(new_prev);
            return -1;
        }
        init_flatbuf_header(new_pkt, (int32_t)width, (int32_t)height, (uint32_t)out_bytes);
        if (ctx->has_valid_frame && ctx->packet && ctx->out_w > 0 && ctx->out_h > 0) {
            const uint8_t *old_rgb = ctx->packet + 88;
            uint8_t *dst_rgb = new_pkt + 88;
            for (int y = 0; y < height; y++) {
                int sy = (int)(((int64_t)y * ctx->out_h) / height);
                const uint8_t *src_row = old_rgb + (size_t)sy * (size_t)ctx->out_w * 3;
                for (int x = 0; x < width; x++) {
                    int sx = (int)(((int64_t)x * ctx->out_w) / width);
                    const uint8_t *px = src_row + (size_t)sx * 3;
                    *dst_rgb++ = px[0];
                    *dst_rgb++ = px[1];
                    *dst_rgb++ = px[2];
                }
            }
        }
        free(ctx->packet);
        free(ctx->rgba_tmp);
        free(ctx->prev_rgb);
        ctx->packet = new_pkt;
        ctx->rgba_tmp = new_rgba;
        ctx->prev_rgb = new_prev;
        ctx->has_prev_rgb = 0;
        ctx->packet_size = 88 + out_bytes;
        ctx->out_w = (int32_t)width;
        ctx->out_h = (int32_t)height;
    }

    if (host && *host)
        snprintf(ctx->host, sizeof(ctx->host), "%s", host);
    if (unix_sock)
        snprintf(ctx->unix_sock, sizeof(ctx->unix_sock), "%s", unix_sock);
    ctx->port = port;
    ctx->startup_connect_timeout_ms = startup_timeout_ms;
    ctx->runtime_connect_timeout_ms = runtime_timeout_ms;
    ctx->fps = fps;
    update_effective_min_interval(ctx, 0);

    if (appid_changed_out)
        *appid_changed_out = (focus_appid != ctx->focus_appid);
    ctx->focus_appid = focus_appid;
    ctx->desktop_capture = desktop_capture;
    ctx->portal_capture = portal_capture;
    return 0;
}

/*
 * Drain all pending connections on the non-blocking control socket and handle
 * QUIT/STOP, STATUS, PAUSE, and RESUME commands.
 */
void accept_ctl_command(struct bridge_ctx *ctx) {
    if (ctx->ctl_fd < 0)
        return;

    for (;;) {
        int client = accept4(ctx->ctl_fd, NULL, NULL, SOCK_CLOEXEC);
        if (client < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)
                break;
            log_msg("CTL", "accept4 failed: %s", strerror(errno));
            break;
        }

        struct pollfd pfd = { .fd = client, .events = POLLIN };
        char cmd[768] = {0};
        if (poll(&pfd, 1, 50) > 0 && (pfd.revents & POLLIN)) {
            ssize_t n = recv(client, cmd, sizeof(cmd) - 1, 0);
            if (n > 0) {
                while (n > 0 && (cmd[n - 1] == '\n' || cmd[n - 1] == '\r'))
                    cmd[--n] = '\0';

                if (strncasecmp(cmd, "QUIT", 4) == 0 || strncasecmp(cmd, "STOP", 4) == 0) {
                    /*
                     * Hold the client socket open in ctx->ctl_client_fd instead
                     * of replying immediately; main() sends "OK\n" only after
                     * PipeWire, EGL, and capture resources have torn down so
                     * `hyperled-bridge -q` waits synchronously for clean exit.
                     */
                    log_msg("CTL", "Received graceful shutdown request");
                    if (ctx->ctl_client_fd >= 0)
                        close(ctx->ctl_client_fd);
                    ctx->ctl_client_fd = client;
                    running = 0;
                    if (ctx->loop)
                        pw_main_loop_quit(ctx->loop);
                    return;
                }

                if (strncasecmp(cmd, "STATUS", 6) == 0) {
                    char status_buf[640];
                    const char *mon = (ctx->active_source == CAPTURE_KMS && ctx->kms.connector_name[0])
                        ? ctx->kms.connector_name : "-";
                    int hdr_active = bridge_effective_hdr_active(ctx);
                    const char *hmode = hdr_mode_str(ctx->hdr_mode);
                    if (ctx->unix_sock[0] != '\0') {
                        snprintf(status_buf, sizeof(status_buf),
                                 "OK connected=%d paused=%d target=unix:%s source=%s monitor=%s hdr=%d hdr_mode=%s\n",
                                 ctx->sock >= 0 ? 1 : 0,
                                 ctx->paused ? 1 : 0,
                                 ctx->unix_sock,
                                 capture_source_str(ctx->active_source),
                                 mon,
                                 hdr_active,
                                 hmode);
                    } else {
                        snprintf(status_buf, sizeof(status_buf),
                                 "OK connected=%d paused=%d target=%s:%d source=%s monitor=%s hdr=%d hdr_mode=%s\n",
                                 ctx->sock >= 0 ? 1 : 0,
                                 ctx->paused ? 1 : 0,
                                 ctx->host,
                                 ctx->port,
                                 capture_source_str(ctx->active_source),
                                 mon,
                                 hdr_active,
                                 hmode);
                    }
                    (void)send(client, status_buf, strlen(status_buf), MSG_NOSIGNAL);
                    close(client);
                    continue;
                }

                if (strncasecmp(cmd, "HDR", 3) == 0 &&
                    (cmd[3] == '\0' || cmd[3] == ' ' || cmd[3] == '\t')) {
                    const char *arg = cmd + 3;
                    while (*arg == ' ' || *arg == '\t')
                        arg++;
                    char reply_buf[160];
                    enum hdr_mode parsed_mode = ctx->hdr_mode;
                    if (*arg == '\0') {
                        snprintf(reply_buf, sizeof(reply_buf), "OK hdr=%d hdr_mode=%s\n",
                                 bridge_effective_hdr_active(ctx), hdr_mode_str(ctx->hdr_mode));
                    } else if (parse_hdr_mode(arg, &parsed_mode) == 0) {
                        ctx->hdr_mode = parsed_mode;
                        log_msg("CTL", "Updated HDR mode -> %s (effective_hdr=%d)",
                                hdr_mode_str(ctx->hdr_mode), bridge_effective_hdr_active(ctx));
                        snprintf(reply_buf, sizeof(reply_buf), "OK hdr=%d hdr_mode=%s\n",
                                 bridge_effective_hdr_active(ctx), hdr_mode_str(ctx->hdr_mode));
                    } else {
                        snprintf(reply_buf, sizeof(reply_buf),
                                 "ERR invalid hdr mode (expected passthrough|auto|on|off)\n");
                    }
                    (void)send(client, reply_buf, strlen(reply_buf), MSG_NOSIGNAL);
                    close(client);
                    continue;
                }

                if (strncasecmp(cmd, "MONITORS", 8) == 0 &&
                    (cmd[8] == '\0' || cmd[8] == ' ' || cmd[8] == '\t')) {
                    char list_buf[512] = {0};
                    char reply_buf[560];
                    (void)kms_list_monitors(list_buf, sizeof(list_buf));
                    snprintf(reply_buf, sizeof(reply_buf), "OK %s\n", list_buf);
                    (void)send(client, reply_buf, strlen(reply_buf), MSG_NOSIGNAL);
                    close(client);
                    continue;
                }

                if (strncasecmp(cmd, "MONITOR ", 8) == 0) {
                    const char *arg = cmd + 8;
                    while (*arg == ' ' || *arg == '\t')
                        arg++;
                    char reply_buf[160];
                    if (*arg == '\0') {
                        snprintf(reply_buf, sizeof(reply_buf), "ERR missing monitor\n");
                    } else if (ctx->active_source == CAPTURE_KMS) {
                        if (kms_open(&ctx->kms, arg) == 0) {
                            if (strcasecmp(arg, "next") == 0)
                                snprintf(ctx->monitor_policy, sizeof(ctx->monitor_policy),
                                         "%s", ctx->kms.connector_name);
                            else
                                snprintf(ctx->monitor_policy, sizeof(ctx->monitor_policy),
                                         "%s", arg);
                            snprintf(reply_buf, sizeof(reply_buf), "OK monitor=%s\n",
                                     ctx->kms.connector_name);
                        } else {
                            snprintf(reply_buf, sizeof(reply_buf), "ERR monitor switch failed\n");
                        }
                    } else {
                        char resolved[64] = {0};
                        if (kms_resolve_monitor_policy(&ctx->kms, ctx->monitor_policy,
                                                       arg, resolved, sizeof(resolved)) == 0) {
                            snprintf(ctx->monitor_policy, sizeof(ctx->monitor_policy),
                                     "%s", resolved);
                            snprintf(reply_buf, sizeof(reply_buf), "OK monitor=%s\n",
                                     ctx->monitor_policy);
                        } else {
                            snprintf(reply_buf, sizeof(reply_buf), "ERR no active KMS outputs\n");
                        }
                    }
                    (void)send(client, reply_buf, strlen(reply_buf), MSG_NOSIGNAL);
                    close(client);
                    continue;
                }

                if (strncasecmp(cmd, "PAUSE", 5) == 0) {
                    if (!ctx->paused) {
                        log_msg("CTL", "Pausing capture (keeping PipeWire stream attached)");
                        ctx->paused = 1;
                        drop_flatbuf_sock(ctx);
                    }
                    const char ok[] = "OK\n";
                    (void)send(client, ok, sizeof(ok) - 1, MSG_NOSIGNAL);
                    close(client);
                    continue;
                }

                if (strncasecmp(cmd, "RESUME", 6) == 0) {
                    char prev_host[sizeof(ctx->host)];
                    char prev_unix[sizeof(ctx->unix_sock)];
                    int prev_port = ctx->port;
                    int prev_runtime_ms = ctx->runtime_connect_timeout_ms;
                    snprintf(prev_host, sizeof(prev_host), "%s", ctx->host);
                    snprintf(prev_unix, sizeof(prev_unix), "%s", ctx->unix_sock);

                    char new_host[256] = {0};
                    char new_unix[sizeof(ctx->unix_sock)] = {0};
                    int new_port = ctx->port;
                    int new_w = ctx->out_w;
                    int new_h = ctx->out_h;
                    int new_fps = ctx->fps;
                    int new_startup_ms = ctx->startup_connect_timeout_ms;
                    int new_runtime_ms = ctx->runtime_connect_timeout_ms;
                    unsigned long long new_appid = (unsigned long long)ctx->focus_appid;
                    int new_desktop_capture = ctx->desktop_capture;
                    int new_portal_capture = ctx->portal_capture;
                    char new_monitor[64] = {0};
                    char new_hdr_str[32] = {0};
                    int appid_changed = 0;

                    int parsed = sscanf(cmd + 6, "%255s %d %d %d %d %107s %d %d %llu %d %d %63s %31s",
                                        new_host, &new_port, &new_w, &new_h, &new_fps,
                                        new_unix, &new_startup_ms, &new_runtime_ms,
                                        &new_appid, &new_desktop_capture, &new_portal_capture,
                                        new_monitor, new_hdr_str);
                    if (parsed >= 5) {
                        enum hdr_mode next_hdr_mode = ctx->hdr_mode;
                        if (parsed >= 13 && new_hdr_str[0] != '\0' && strcmp(new_hdr_str, "-") != 0) {
                            if (parse_hdr_mode(new_hdr_str, &next_hdr_mode) < 0) {
                                const char err[] = "ERR invalid hdr mode\n";
                                (void)send(client, err, sizeof(err) - 1, MSG_NOSIGNAL);
                                close(client);
                                continue;
                            }
                        }
                        const char *unix_arg = NULL;
                        if (parsed >= 6)
                            unix_arg = (strcmp(new_unix, "-") == 0) ? "" : new_unix;

                        if (apply_runtime_config(ctx, new_host, new_port, new_w, new_h, new_fps,
                                                 unix_arg, new_startup_ms, new_runtime_ms,
                                                 (uint64_t)new_appid, new_desktop_capture,
                                                 new_portal_capture, &appid_changed) < 0) {
                            const char err[] = "ERR invalid config\n";
                            (void)send(client, err, sizeof(err) - 1, MSG_NOSIGNAL);
                            close(client);
                            continue;
                        }
                        ctx->hdr_mode = next_hdr_mode;
                        if (parsed >= 12 && new_monitor[0] != '\0' && strcmp(new_monitor, "-") != 0 &&
                            strcasecmp(new_monitor, "next") != 0 &&
                            strcmp(new_monitor, ctx->monitor_policy) != 0) {
                            snprintf(ctx->monitor_policy, sizeof(ctx->monitor_policy), "%s", new_monitor);
                            if (ctx->active_source == CAPTURE_KMS)
                                (void)kms_open(&ctx->kms, ctx->monitor_policy);
                        }
                    }

                    int prev_is_unix = (prev_unix[0] != '\0');
                    int new_is_unix = (ctx->unix_sock[0] != '\0');
                    int target_changed = (prev_is_unix != new_is_unix) ||
                        (new_is_unix
                             ? (strcmp(prev_unix, ctx->unix_sock) != 0)
                             : (strcmp(prev_host, ctx->host) != 0 || prev_port != ctx->port));

                    if (target_changed) {
                        drop_flatbuf_sock(ctx);
                    } else if (ctx->sock >= 0) {
                        if (check_flatbuf_rx(ctx) < 0) {
                            drop_flatbuf_sock(ctx);
                        } else if (!new_is_unix && ctx->runtime_connect_timeout_ms != prev_runtime_ms) {
                            configure_connected_tcp_sock(ctx->sock, ctx->runtime_connect_timeout_ms);
                        }
                    }

                    ctx->paused = 0;
                    ctx->portal_declined = 0;
                    ctx->logged_first_tx = 0;
                    ctx->last_reconnect_ns = 0;
                    ctx->next_frame_ns = 0;
                    if (ctx->sock < 0)
                        ctx->last_tx_ns = 0;
                    kms_update_timer_interval(ctx);
                    x11_update_timer_interval(ctx);

                    if (ctx->unix_sock[0] != '\0') {
                        log_msg("CTL", "Resumed capture: target=unix:%s res=%dx%d fps=%d focus_appid=%" PRIu64 " (%s)%s",
                                ctx->unix_sock, ctx->out_w, ctx->out_h, ctx->fps, ctx->focus_appid,
                                ctx->focus_appid == 0 ? "composite" : "game-only",
                                ctx->sock >= 0 ? " [keeping FlatBuffers socket open]" : "");
                    } else {
                        log_msg("CTL", "Resumed capture: target=%s:%d res=%dx%d fps=%d focus_appid=%" PRIu64 " (%s) tcp_timeout(startup=%dms, runtime=%dms)%s",
                                ctx->host, ctx->port, ctx->out_w, ctx->out_h, ctx->fps, ctx->focus_appid,
                                ctx->focus_appid == 0 ? "composite" : "game-only",
                                ctx->startup_connect_timeout_ms, ctx->runtime_connect_timeout_ms,
                                ctx->sock >= 0 ? " [keeping FlatBuffers socket open]" : "");
                    }

                    const char ok[] = "OK\n";
                    (void)send(client, ok, sizeof(ok) - 1, MSG_NOSIGNAL);
                    close(client);

                    /*
                     * Only tear down and reconnect the active capture session
                     * when a setting that cannot be updated in-place changed:
                     *   - focus_appid changed on Gamescope (requires PipeWire
                     *     format renegotiation)
                     *   - desktop_capture was disabled while in a Desktop backend
                     *   - portal_capture was disabled while in Portal capture
                     */
                    if ((appid_changed && ctx->active_source == CAPTURE_GAMESCOPE && ctx->stream) ||
                        (!ctx->desktop_capture &&
                         (ctx->active_source == CAPTURE_KMS ||
                          ctx->active_source == CAPTURE_X11 ||
                          ctx->active_source == CAPTURE_PORTAL)) ||
                        (!ctx->portal_capture && ctx->active_source == CAPTURE_PORTAL)) {
                        ctx->reconnect_stream = 1;
                        if (ctx->loop && !ctx->draining_stream)
                            pw_main_loop_quit(ctx->loop);
                        return;
                    }

                    if (ctx->sock < 0 && ctx->loop && ctx->active_source != CAPTURE_NONE)
                        ensure_flatbuf_connected(ctx, now_monotonic_ns());
                    continue;
                }
            }
        }

        const char err[] = "ERR\n";
        (void)send(client, err, sizeof(err) - 1, MSG_NOSIGNAL);
        close(client);
    }
}

void on_ctl_io(void *data, int fd, uint32_t mask) {
    (void)fd;
    (void)mask;
    accept_ctl_command((struct bridge_ctx *)data);
}

/*
 * Sleep up to timeout_ms between outer-loop retries while remaining responsive
 * to signals, control-socket IPC (e.g. QUIT or RESUME), and 1s keepalives.
 */
void sleep_interruptible(struct bridge_ctx *ctx, int timeout_ms) {
    if (!running || timeout_ms <= 0)
        return;

    uint64_t deadline_ns = now_monotonic_ns() + (uint64_t)timeout_ms * 1000000ULL;
    /*
     * Main supervisory loop: each iteration establishes a fresh PipeWire main
     * loop and core connection, runs the discovery phase (waiting for Gamescope
     * or a Desktop Mode backend), executes the selected capture backend until
     * it exits or is preempted, tears down PipeWire resources cleanly, and
     * sleeps briefly (20ms on explicit switch/reconnect, 150ms after a healthy
     * session, 2000ms on idle/error) before re-probing.
     */
    while (running) {
        uint64_t now = now_monotonic_ns();
        if (now >= deadline_ns)
            break;

        uint64_t rem_ms = (deadline_ns - now + 999999ULL) / 1000000ULL;
        int step_ms = rem_ms > 250 ? 250 : (int)rem_ms;

        struct pollfd pfd = {
            .fd = ctx->ctl_fd,
            .events = POLLIN,
        };
        int nfds = ctx->ctl_fd >= 0 ? 1 : 0;
        int rc = poll(nfds ? &pfd : NULL, nfds, step_ms);
        if (rc > 0 && (pfd.revents & POLLIN)) {
            int was_paused = ctx->paused;
            uint64_t prev_appid = ctx->focus_appid;
            accept_ctl_command(ctx);
            if (!running || (was_paused && !ctx->paused) || ctx->focus_appid != prev_appid)
                break;
        }

        if (running && !ctx->paused && ctx->sock >= 0)
            process_keepalive_tick(ctx, now_monotonic_ns());
    }
}
