/* Native launcher for a separately installed Python runtime; no shell. */
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <limits.h>

static int usable_python(const char *path) {
    return path && path[0] == '/' && access(path, X_OK) == 0;
}

static int read_python_path(const char *path, char *python, size_t capacity) {
    FILE *stream = fopen(path, "r");
    if (!stream) return 0;
    if (!fgets(python, (int)capacity, stream)) { fclose(stream); return 0; }
    fclose(stream);
    python[strcspn(python, "\r\n")] = '\0';
    return usable_python(python);
}

int main(int argc, char **argv) {
    char executable[PATH_MAX], config[PATH_MAX], python[PATH_MAX];
    uint32_t length = sizeof(executable);
    if (_NSGetExecutablePath(executable, &length) != 0) {
        fputs("PPLD: launcher path too long\n", stderr); return 1;
    }
    char *last = strrchr(executable, '/');
    if (!last) return 1;
    *last = '\0';
    int count = snprintf(config, sizeof(config), "%s/../Resources/python_path.txt", executable);
    if (count < 0 || (size_t)count >= sizeof(config)) return 1;
    int found = read_python_path(config, python, sizeof(python));
    const char *override = getenv("PPLD_PYTHON");
    if (!found && usable_python(override)) {
        if (snprintf(python, sizeof(python), "%s", override) >= (int)sizeof(python)) return 1;
        found = 1;
    }
    const char *home = getenv("HOME");
    if (!found && home && home[0] == '/') {
        int user_count = snprintf(config, sizeof(config),
            "%s/Library/Application Support/Probe Plate Layout Designer/python_path.txt", home);
        if (user_count > 0 && (size_t)user_count < sizeof(config))
            found = read_python_path(config, python, sizeof(python));
    }
    const char *candidates[] = {
        "/opt/anaconda3/envs/probe-plate-layout-designer/bin/python",
        "/opt/anaconda3/envs/ppld/bin/python",
        "/opt/miniconda3/envs/probe-plate-layout-designer/bin/python",
        "/opt/miniconda3/envs/ppld/bin/python",
        NULL
    };
    for (int i = 0; !found && candidates[i]; i++) {
        if (usable_python(candidates[i])) {
            if (snprintf(python, sizeof(python), "%s", candidates[i]) >= (int)sizeof(python)) return 1;
            found = 1;
        }
    }
    if (!found && home && home[0] == '/') {
        const char *roots[] = {"anaconda3", "miniconda3", NULL};
        const char *names[] = {"probe-plate-layout-designer", "ppld", NULL};
        for (int i = 0; !found && roots[i]; i++) for (int j = 0; !found && names[j]; j++) {
            int n = snprintf(python, sizeof(python), "%s/%s/envs/%s/bin/python", home, roots[i], names[j]);
            if (n > 0 && (size_t)n < sizeof(python) && usable_python(python)) found = 1;
        }
    }
    if (!found) {
        fputs("PPLD: installed Python environment unavailable. Install the supplied PPLD wheel and configure python_path.txt as documented.\n", stderr);
        return 1;
    }
    char **arguments = calloc((size_t)argc + 5, sizeof(char *));
    if (!arguments) return 1;
    arguments[0] = python;
    arguments[1] = "-B";
    arguments[2] = "-m";
    arguments[3] = "probe_plate_layout.gui";
    for (int i = 1; i < argc; i++) arguments[i + 3] = argv[i];
    execv(python, arguments);
    perror("PPLD runtime launch");
    free(arguments);
    return 1;
}
