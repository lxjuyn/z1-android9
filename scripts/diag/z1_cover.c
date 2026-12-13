// Reconstruct the extended movie in tmpfs. Any mismatch leaves stock media selected.
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>
#include "movie.h"

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    FILE *in = fopen(argv[1], "rb");
    unsigned char *data = malloc(INPUT_SIZE);
    if (!in || !data || fread(data, 1, INPUT_SIZE, in) != INPUT_SIZE ||
        fgetc(in) != EOF || ferror(in) || crc32(0, data, INPUT_SIZE) != INPUT_CRC)
        return 3;
    fclose(in);
    for (size_t i = 0; i < sizeof(spans)/sizeof(spans[0]); i++)
        memcpy(movie + spans[i][0], data + spans[i][1], spans[i][2]);
    free(data);
    if (crc32(0, movie, sizeof(movie)) != OUTPUT_CRC) return 4;
    int fd = open(argv[2], O_WRONLY | O_CREAT | O_EXCL, 0644);
    if (fd < 0) return 5;
    if (write(fd, movie, sizeof(movie)) != sizeof(movie) ||
        fchmod(fd, 0644) || close(fd)) {
        unlink(argv[2]);
        return 6;
    }
    return 0;
}
