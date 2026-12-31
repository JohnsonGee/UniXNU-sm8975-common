#include "bridge.h"
#include "ArtPower/Qup.h"

static void arguments(void)
{
    struct ArtQup4 qup = {0};
    struct ArtQupRate rate;
    const struct ArtIo io = bridge(1);
    for (unsigned closed = 0; closed < 5; ++closed) {
        const struct ArtIo bad = incomplete(closed);
        // A failed open must also close an open instance.
        require(art_qup4_open(&qup, &io) && !art_qup4_open(&qup, closed < 4 ? &bad : 0));
        require(!art_qup4_on(&qup, 0) && !art_qup4_off(&qup, 0) &&
                !art_qup4_rate(&qup, 0, 1, 1, 1, &rate));
    }
    require(!art_qup4_open(0, &io) && !art_qup4_on(0, 0) && !art_qup4_off(0, 0) &&
            !art_qup4_rate(0, 0, 1, 1, 1, &rate));
    require(art_qup4_open(&qup, &io) && !art_qup4_rate(&qup, 0, 1, 1, 1, 0));
}

int main(void)
{
    arguments();
    struct ArtQup4 qup = {0};
    char op;
    while (scanf(" %c", &op) == 1) {
        const uint32_t first = number();
        if (op == 'o') {
            const struct ArtIo io = bridge(first);
            printf("= %x\n", art_qup4_open(&qup, &io));
        } else if (op == '+') {
            printf("= %x\n", art_qup4_on(&qup, first));
        } else if (op == '-') {
            printf("= %x\n", art_qup4_off(&qup, first));
        } else if (op == 'f') {
            const uint32_t serial = number(), ceiling = number(), oversampling = number();
            struct ArtQupRate rate = {0xa5, 0xa5, 0xa5};
            const bool ok = art_qup4_rate(&qup, first, serial, ceiling, oversampling, &rate);
            require(ok || (rate.level == 0xa5 && rate.source_hz == 0xa5 && rate.serial_hz == 0xa5));
            if (ok) printf("= 1 %x %x %x\n", rate.level, rate.source_hz, rate.serial_hz);
            else puts("= 0");
        } else {
            abort();
        }
        fflush(stdout);
    }
    return 0;
}
