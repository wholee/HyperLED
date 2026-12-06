/*
 * capture_kms.c - Silent DRM/KMS scanout framebuffer capture via PRIME DMA-BUF + EGL.
 */

#define _GNU_SOURCE
#include "bridge.h"

#include <dirent.h>
#include <drm_fourcc.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <xf86drm.h>
#include <xf86drmMode.h>

/* --- DRM/KMS Capture (silent GPU zero-copy desktop capture, requires CAP_SYS_ADMIN) --- */

/*
 * Close GEM handles returned by drmModeGetFB2().
 * drmModeGetFB2() creates a new GEM handle reference for each plane, and
 * multi-plane framebuffers frequently share the same handle across planes;
 * deduplicate before issuing DRM_IOCTL_GEM_CLOSE to avoid double-closing.
 */
static void kms_close_fb2_handles(int fd, const drmModeFB2 *fb2) {
    if (fd < 0 || !fb2)
        return;
    for (int i = 0; i < 4; i++) {
        uint32_t h = fb2->handles[i];
        if (h == 0)
            continue;
        int dup = 0;
        for (int prev = 0; prev < i; prev++) {
            if (fb2->handles[prev] == h) {
                dup = 1;
                break;
            }
        }
        if (!dup) {
            struct drm_gem_close gc;
            memset(&gc, 0, sizeof(gc));
            gc.handle = h;
            (void)drmIoctl(fd, DRM_IOCTL_GEM_CLOSE, &gc);
        }
    }
}

/*
 * Fallback for atomic KMS compositors where crtc->buffer_id is 0: walk all
 * universal planes attached to crtc_id and return the FB ID of the plane
 * whose "type" property is DRM_PLANE_TYPE_PRIMARY.
 */
static uint32_t kms_find_primary_plane_fb(int fd, uint32_t crtc_id) {
    drmModePlaneResPtr pres = drmModeGetPlaneResources(fd);
    if (!pres)
        return 0;

    uint32_t found_fb = 0;
    for (uint32_t i = 0; i < pres->count_planes && found_fb == 0; i++) {
        drmModePlanePtr pl = drmModeGetPlane(fd, pres->planes[i]);
        if (!pl)
            continue;
        if (pl->crtc_id == crtc_id && pl->fb_id != 0) {
            drmModeObjectPropertiesPtr props =
                drmModeObjectGetProperties(fd, pl->plane_id, DRM_MODE_OBJECT_PLANE);
            int is_primary = 0;
            if (props) {
                for (uint32_t p = 0; p < props->count_props; p++) {
                    drmModePropertyPtr prop = drmModeGetProperty(fd, props->props[p]);
                    if (prop) {
                        if (strcmp(prop->name, "type") == 0 &&
                            props->prop_values[p] == DRM_PLANE_TYPE_PRIMARY) {
                            is_primary = 1;
                        }
                        drmModeFreeProperty(prop);
                    }
                    if (is_primary)
                        break;
                }
                drmModeFreeObjectProperties(props);
            }
            if (is_primary)
                found_fb = pl->fb_id;
        }
        drmModeFreePlane(pl);
    }
    drmModeFreePlaneResources(pres);
    return found_fb;
}

static uint32_t kms_get_crtc_fb_id(int fd, uint32_t crtc_id) {
    drmModeCrtcPtr crtc = drmModeGetCrtc(fd, crtc_id);
    if (!crtc)
        return 0;
    uint32_t fb_id = crtc->mode_valid ? crtc->buffer_id : 0;
    int valid = crtc->mode_valid;
    drmModeFreeCrtc(crtc);
    if (fb_id == 0 && valid)
        fb_id = kms_find_primary_plane_fb(fd, crtc_id);
    return fb_id;
}

/*
 * Verify that fb_id can actually be inspected and exported as a PRIME DMA-BUF
 * (which requires CAP_SYS_ADMIN or DRM master on Linux); fails cleanly when
 * running unprivileged so we fall through to X11 or Wayland Portal.
 */
static int kms_test_fb_export(int fd, uint32_t fb_id) {
    drmModeFB2Ptr fb2 = drmModeGetFB2(fd, fb_id);
    if (!fb2)
        return 0;

    int ok = 0;
    if (fb2->width > 0 && fb2->height > 0 && fb2->handles[0] != 0) {
        int dmabuf_fd = -1;
        if (drmPrimeHandleToFD(fd, fb2->handles[0], DRM_CLOEXEC, &dmabuf_fd) == 0 &&
            dmabuf_fd >= 0) {
            close(dmabuf_fd);
            ok = 1;
        }
    }
    kms_close_fb2_handles(fd, fb2);
    drmModeFreeFB2(fb2);
    return ok;
}

static uint32_t kms_find_active_crtc_on_fd(int fd) {
    drmModeResPtr res = drmModeGetResources(fd);
    if (!res)
        return 0;

    uint32_t chosen = 0;
    for (int i = 0; i < res->count_crtcs && chosen == 0; i++) {
        uint32_t cid = res->crtcs[i];
        uint32_t fb_id = kms_get_crtc_fb_id(fd, cid);
        if (fb_id != 0 && kms_test_fb_export(fd, fb_id))
            chosen = cid;
    }
    drmModeFreeResources(res);
    return chosen;
}

void kms_close(struct kms_ctx *k) {
    if (!k)
        return;
    if (k->fd >= 0) {
        close(k->fd);
        k->fd = -1;
    }
    k->crtc_id = 0;
    k->last_w = 0;
    k->last_h = 0;
    k->last_fourcc = 0;
    k->last_mod = 0;
    k->consecutive_misses = 0;
    k->card_path[0] = '\0';
}

/*
 * Probe /dev/dri/card0..7 for a DRM device with an active, PRIME-exportable
 * CRTC scanout framebuffer. Enables DRM_CLIENT_CAP_UNIVERSAL_PLANES so
 * primary planes are visible under atomic modesetting.
 */
int kms_open(struct kms_ctx *k) {
    kms_close(k);
    for (int idx = 0; idx < 8; idx++) {
        char path[64];
        snprintf(path, sizeof(path), "/dev/dri/card%d", idx);
        int fd = open(path, O_RDONLY | O_CLOEXEC);
        if (fd < 0)
            continue;

        (void)drmSetClientCap(fd, DRM_CLIENT_CAP_UNIVERSAL_PLANES, 1);
        uint32_t crtc_id = kms_find_active_crtc_on_fd(fd);
        if (crtc_id != 0) {
            k->fd = fd;
            k->crtc_id = crtc_id;
            snprintf(k->card_path, sizeof(k->card_path), "%s", path);
            log_msg("KMS", "Opened DRM/KMS desktop capture on %s (crtc_id=%u)", path, crtc_id);
            return 0;
        }
        close(fd);
    }
    return -1;
}

int kms_probe_available(const struct bridge_ctx *ctx) {
    if (!ctx->egl.ready)
        return 0;
    struct kms_ctx probe = { .fd = -1 };
    if (kms_open(&probe) == 0) {
        kms_close(&probe);
        return 1;
    }
    return 0;
}

void kms_update_timer_interval(struct bridge_ctx *ctx) {
    if (!ctx || !ctx->kms_timer || !ctx->loop)
        return;
    struct pw_loop *pw_loop = pw_main_loop_get_loop(ctx->loop);
    if (!pw_loop)
        return;
    int eff_fps = ctx->fps > 0 ? ctx->fps : 60;
    uint64_t ns = 1000000000ULL / (uint64_t)eff_fps;
    if (ns < 1000000ULL)
        ns = 1000000ULL;
    struct timespec ts = {
        .tv_sec = (time_t)(ns / 1000000000ULL),
        .tv_nsec = (long)(ns % 1000000000ULL),
    };
    pw_loop_update_timer(pw_loop, ctx->kms_timer, &ts, &ts, false);
}

/*
 * Grab the current CRTC scanout framebuffer via drmModeGetFB2(), export each
 * plane's GEM handle to a DMA-BUF FD via drmPrimeHandleToFD(), import into
 * EGL with its FourCC and DRM modifier, downscale on the GPU into the FBO,
 * and pack RGB24 into ctx->packet + 88.
 */
static int kms_grab_frame_egl(struct bridge_ctx *ctx, uint64_t now) {
    struct kms_ctx *k = &ctx->kms;
    if (k->fd < 0 || !ctx->egl.ready)
        return -1;

    uint32_t fb_id = kms_get_crtc_fb_id(k->fd, k->crtc_id);
    if (fb_id == 0) {
        uint32_t new_crtc = kms_find_active_crtc_on_fd(k->fd);
        if (new_crtc != 0) {
            if (new_crtc != k->crtc_id) {
                log_msg("KMS", "Active CRTC changed: %u -> %u", k->crtc_id, new_crtc);
                k->crtc_id = new_crtc;
            }
            fb_id = kms_get_crtc_fb_id(k->fd, k->crtc_id);
        }
    }
    if (fb_id == 0)
        return -1;

    drmModeFB2Ptr fb2 = drmModeGetFB2(k->fd, fb_id);
    if (!fb2) {
        if (should_log_err(ctx, now))
            log_msg("KMS", "drmModeGetFB2(fb=%u) failed: %s", fb_id, strerror(errno));
        return -1;
    }

    if (fb2->width == 0 || fb2->height == 0 || fb2->width > 16384 || fb2->height > 16384 ||
        fb2->handles[0] == 0) {
        kms_close_fb2_handles(k->fd, fb2);
        drmModeFreeFB2(fb2);
        return -1;
    }

    static const EGLint fd_attrs[4] = {
        EGL_DMA_BUF_PLANE0_FD_EXT, EGL_DMA_BUF_PLANE1_FD_EXT,
        EGL_DMA_BUF_PLANE2_FD_EXT, EGL_DMA_BUF_PLANE3_FD_EXT
    };
    static const EGLint off_attrs[4] = {
        EGL_DMA_BUF_PLANE0_OFFSET_EXT, EGL_DMA_BUF_PLANE1_OFFSET_EXT,
        EGL_DMA_BUF_PLANE2_OFFSET_EXT, EGL_DMA_BUF_PLANE3_OFFSET_EXT
    };
    static const EGLint pitch_attrs[4] = {
        EGL_DMA_BUF_PLANE0_PITCH_EXT, EGL_DMA_BUF_PLANE1_PITCH_EXT,
        EGL_DMA_BUF_PLANE2_PITCH_EXT, EGL_DMA_BUF_PLANE3_PITCH_EXT
    };
    static const EGLint mod_lo_attrs[4] = {
        EGL_DMA_BUF_PLANE0_MODIFIER_LO_EXT, EGL_DMA_BUF_PLANE1_MODIFIER_LO_EXT,
        EGL_DMA_BUF_PLANE2_MODIFIER_LO_EXT, EGL_DMA_BUF_PLANE3_MODIFIER_LO_EXT
    };
    static const EGLint mod_hi_attrs[4] = {
        EGL_DMA_BUF_PLANE0_MODIFIER_HI_EXT, EGL_DMA_BUF_PLANE1_MODIFIER_HI_EXT,
        EGL_DMA_BUF_PLANE2_MODIFIER_HI_EXT, EGL_DMA_BUF_PLANE3_MODIFIER_HI_EXT
    };

    int plane_fds[4] = { -1, -1, -1, -1 };
    /*
     * Build the EGL_LINUX_DMA_BUF_EXT attribute list for up to 4 planes.
     * Each plane supplies FD, byte offset, row pitch (stride), and—when a
     * valid DRM modifier was negotiated—the 64-bit modifier split across
     * LO/HI 32-bit EGLint attributes (required by EGL_EXT_image_dma_buf_import_modifiers).
     */
    EGLint attrs[64];
    int n = 0;
    attrs[n++] = EGL_WIDTH;
    attrs[n++] = (EGLint)fb2->width;
    attrs[n++] = EGL_HEIGHT;
    attrs[n++] = (EGLint)fb2->height;
    attrs[n++] = EGL_LINUX_DRM_FOURCC_EXT;
    attrs[n++] = (EGLint)fb2->pixel_format;

    int has_mod = (fb2->flags & DRM_MODE_FB_MODIFIERS) &&
                  (fb2->modifier != DRM_FORMAT_MOD_INVALID);

    int valid_planes = 0;
    for (int i = 0; i < 4; i++) {
        if (fb2->handles[i] == 0)
            break;
        if (drmPrimeHandleToFD(k->fd, fb2->handles[i], DRM_CLOEXEC,
                               &plane_fds[i]) != 0 || plane_fds[i] < 0) {
            if (should_log_err(ctx, now)) {
                log_msg("KMS", "drmPrimeHandleToFD(plane=%d) failed: %s", i, strerror(errno));
            }
            valid_planes = 0;
            break;
        }
        attrs[n++] = fd_attrs[i];
        attrs[n++] = (EGLint)plane_fds[i];
        attrs[n++] = off_attrs[i];
        attrs[n++] = (EGLint)fb2->offsets[i];
        attrs[n++] = pitch_attrs[i];
        attrs[n++] = (EGLint)fb2->pitches[i];
        if (has_mod) {
            attrs[n++] = mod_lo_attrs[i];
            attrs[n++] = (EGLint)(fb2->modifier & 0xffffffffULL);
            attrs[n++] = mod_hi_attrs[i];
            attrs[n++] = (EGLint)(fb2->modifier >> 32);
        }
        valid_planes++;
    }
    attrs[n++] = EGL_NONE;

    int rc = -1;
    if (valid_planes > 0) {
        if (fb2->width != k->last_w || fb2->height != k->last_h ||
            fb2->pixel_format != k->last_fourcc ||
            (has_mod ? fb2->modifier : 0ULL) != k->last_mod) {
            k->last_w = fb2->width;
            k->last_h = fb2->height;
            k->last_fourcc = fb2->pixel_format;
            k->last_mod = has_mod ? fb2->modifier : 0ULL;
            log_msg("KMS", "Scanout FB: %ux%u fourcc=0x%x planes=%d mod=0x%" PRIx64,
                    fb2->width, fb2->height, fb2->pixel_format, valid_planes, k->last_mod);
        }

        if (eglMakeCurrent(ctx->egl.dpy, EGL_NO_SURFACE, EGL_NO_SURFACE, ctx->egl.ctx)) {
            EGLImageKHR img = ctx->egl.create_image(
                ctx->egl.dpy, EGL_NO_CONTEXT, EGL_LINUX_DMA_BUF_EXT, NULL, attrs);
            if (img != EGL_NO_IMAGE_KHR) {
                glBindFramebuffer(GL_FRAMEBUFFER, ctx->egl.fbo);
                glViewport(0, 0, ctx->out_w, ctx->out_h);
                glUseProgram(ctx->egl.prog);

                glActiveTexture(GL_TEXTURE0);
                glBindTexture(GL_TEXTURE_EXTERNAL_OES, ctx->egl.ext_tex);
                ctx->egl.image_target_tex2d(GL_TEXTURE_EXTERNAL_OES, img);

                static const GLfloat quad[8] = {
                    -1.0f, -1.0f,
                     1.0f, -1.0f,
                    -1.0f,  1.0f,
                     1.0f,  1.0f
                };
                glEnableVertexAttribArray(0);
                glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 0, quad);
                glDrawArrays(GL_TRIANGLE_STRIP, 0, 4);

                glPixelStorei(GL_PACK_ALIGNMENT, 1);
                glReadPixels(0, 0, ctx->out_w, ctx->out_h, GL_RGBA, GL_UNSIGNED_BYTE, ctx->rgba_tmp);

                glBindTexture(GL_TEXTURE_EXTERNAL_OES, 0);
                ctx->egl.destroy_image(ctx->egl.dpy, img);

                /* Strip alpha channel from GL_RGBA readback into tightly packed RGB24. */
    size_t px_count = (size_t)ctx->out_w * (size_t)ctx->out_h;
                const uint8_t *src = ctx->rgba_tmp;
                uint8_t *dst = ctx->packet + 88;
                for (size_t i = 0; i < px_count; i++) {
                    dst[0] = src[0];
                    dst[1] = src[1];
                    dst[2] = src[2];
                    src += 4;
                    dst += 3;
                }
                rc = 0;
            } else if (should_log_err(ctx, now)) {
                log_msg("KMS", "eglCreateImageKHR failed (err=0x%x, %ux%u, fourcc=0x%x, planes=%d, mod=0x%" PRIx64 ")",
                        eglGetError(), fb2->width, fb2->height, fb2->pixel_format,
                        valid_planes, has_mod ? fb2->modifier : 0ULL);
            }
        } else if (should_log_err(ctx, now)) {
            log_msg("KMS", "eglMakeCurrent failed (err=0x%x)", eglGetError());
        }
    }

    for (int i = 0; i < 4; i++) {
        if (plane_fds[i] >= 0)
            close(plane_fds[i]);
    }
    kms_close_fb2_handles(k->fd, fb2);
    drmModeFreeFB2(fb2);
    return rc;
}

/*
 * Periodic PipeWire timer callback driving DRM/KMS capture at ctx->fps.
 * After 90 consecutive failed grabs (e.g. display slept or compositor switched),
 * quits the inner loop so main() can re-probe capture sources.
 */
void on_kms_frame_timer(void *data, uint64_t expirations) {
    (void)expirations;
    struct bridge_ctx *ctx = data;
    if (!running || ctx->kms.fd < 0) {
        if (ctx->loop)
            pw_main_loop_quit(ctx->loop);
        return;
    }

    if (ctx->paused)
        return;

    uint64_t now = now_monotonic_ns();
    ensure_flatbuf_connected(ctx, now);
    if (ctx->sock < 0)
        return;

    ctx->stat_rx++;
    if (kms_grab_frame_egl(ctx, now) < 0) {
        ctx->stat_fail++;
        ctx->kms.consecutive_misses++;
        if (ctx->kms.consecutive_misses >= 90) {
            log_msg("KMS", "No active KMS scanout framebuffer; re-probing capture sources...");
            if (ctx->loop)
                pw_main_loop_quit(ctx->loop);
            return;
        }
        maybe_log_stats(ctx, now);
        return;
    }

    ctx->kms.consecutive_misses = 0;
    ctx->has_valid_frame = 1;
    ctx->last_frame_ns = now;
    ctx->stat_ok++;
    if (check_flatbuf_rx(ctx) < 0 || send_all(ctx->sock, ctx->packet, ctx->packet_size) < 0) {
        drop_flatbuf_sock(ctx);
        return;
    }
    ctx->last_tx_ns = now;
    ctx->stat_sent++;
    log_first_tx_frame(ctx);
    maybe_log_stats(ctx, now);
}
