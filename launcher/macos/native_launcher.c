/*
 * [P323R-4] Minimal native (Mach-O) launcher for the Split Probe Designer
 * .app bundle.
 *
 * Why this exists: a plain shell script is not a valid CFBundleExecutable
 * for a Finder/LaunchServices-mediated launch on Apple Silicon --
 * LaunchServices cannot determine an interpreted script's architecture and
 * can prompt to install Rosetta 2, even though every real runtime
 * dependency (the conda env, Bowtie2, BLAST, Primer3, RNAfold, Python
 * itself) is already native arm64 (confirmed in
 * docs/native_launcher_architecture_P323R.md). This tiny native
 * executable's only job is to give LaunchServices a real Mach-O binary to
 * launch.
 *
 * Responsibilities (deliberately minimal -- see P323R-4):
 *   1. Resolve this executable's own on-disk (bundle) location.
 *   2. Build the absolute path to
 *      Contents/Resources/launch_split_probe_designer.sh, next to it.
 *   3. exec /bin/bash on that script.
 *   4. Never modify the environment -- execv() inherits it as-is.
 *   5. stdout/stderr are inherited file descriptors, so they flow straight
 *      into whatever redirected them (Finder gives none; a terminal test
 *      run gives its own); the shell script's own logging
 *      (~/Library/Logs/SplitProbeDesigner/launcher.log) remains the real
 *      source of truth either way.
 *   6. Because this uses exec() (process image replacement, not
 *      spawn+wait), the shell script's exit code automatically *becomes*
 *      this process's exit code -- nothing here needs to capture or
 *      forward it explicitly.
 *
 * Everything else -- conda discovery, environment audit, `conda run`,
 * application launch, logging -- stays the sole responsibility of
 * scripts/launch_split_probe_designer.sh (copied into the bundle as
 * Contents/Resources/launch_split_probe_designer.sh at install time). None
 * of that logic is duplicated here.
 */

#include <mach-o/dyld.h>
#include <libgen.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(void) {
    char exe_path_raw[PATH_MAX];
    char exe_path[PATH_MAX];
    char macos_dir_buf[PATH_MAX];
    char contents_dir_buf[PATH_MAX];
    char script_path[PATH_MAX];
    char *macos_dir;
    char *contents_dir;
    uint32_t size = sizeof(exe_path_raw);

    if (_NSGetExecutablePath(exe_path_raw, &size) != 0) {
        fprintf(stderr, "split-probe-designer launcher: executable path buffer too small\n");
        return 70;
    }
    if (realpath(exe_path_raw, exe_path) == NULL) {
        fprintf(stderr, "split-probe-designer launcher: realpath failed for %s\n", exe_path_raw);
        return 70;
    }

    /* exe_path = .../Split Probe Designer.app/Contents/MacOS/split-probe-designer
     * dirname()   -> .../Contents/MacOS
     * dirname()x2 -> .../Contents
     * dirname() may modify its argument, so operate on private copies. */
    strncpy(macos_dir_buf, exe_path, sizeof(macos_dir_buf) - 1);
    macos_dir_buf[sizeof(macos_dir_buf) - 1] = '\0';
    macos_dir = dirname(macos_dir_buf);

    strncpy(contents_dir_buf, macos_dir, sizeof(contents_dir_buf) - 1);
    contents_dir_buf[sizeof(contents_dir_buf) - 1] = '\0';
    contents_dir = dirname(contents_dir_buf);

    if (snprintf(script_path, sizeof(script_path), "%s/Resources/launch_split_probe_designer.sh", contents_dir)
        >= (int)sizeof(script_path)) {
        fprintf(stderr, "split-probe-designer launcher: bundle path too long\n");
        return 70;
    }

    if (access(script_path, X_OK) != 0) {
        fprintf(stderr, "split-probe-designer launcher: shell launcher not found or not executable: %s\n", script_path);
        return 70;
    }

    {
        char *bash_argv[3];
        bash_argv[0] = (char *)"/bin/bash";
        bash_argv[1] = script_path;
        bash_argv[2] = NULL;
        execv("/bin/bash", bash_argv);
        /* execv() only returns on failure. */
        fprintf(stderr, "split-probe-designer launcher: execv failed for /bin/bash %s\n", script_path);
        return 71;
    }
}
