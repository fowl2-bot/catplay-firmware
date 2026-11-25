/* Compile and link only. Never execute this diagnostic on the build host. */
#include <stdint.h>
#include <dbus/dbus.h>
#include <openssl/ssl.h>
#include <libusb.h>
#include <turbojpeg.h>
#include <opus.h>
#include <pixman.h>
#include <x264.h>
#include <libyuv/planar_functions.h>

int main(void) {
    int major, minor, micro;
    x264_param_t param;
    dbus_get_version(&major, &minor, &micro);
    x264_param_default(&param);
    return (int)(OpenSSL_version_num() + (uintptr_t)TLS_method() +
           (uintptr_t)libusb_get_version() + (uintptr_t)tjGetErrorStr2(0) +
           (uintptr_t)opus_get_version_string() + pixman_version() +
           (uintptr_t)&I420Copy + major + param.i_width);
}
