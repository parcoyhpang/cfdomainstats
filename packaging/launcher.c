#include <Python.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int bundle_resources(char *out, size_t n) {
    char exe[PATH_MAX];
    uint32_t size = (uint32_t)sizeof(exe);
    if (_NSGetExecutablePath(exe, &size) != 0) {
        return -1;
    }
    char resolved[PATH_MAX];
    if (realpath(exe, resolved) == NULL) {
        return -1;
    }
    char *slash = strrchr(resolved, '/');
    if (slash == NULL) {
        return -1;
    }
    *slash = '\0';
    slash = strrchr(resolved, '/');
    if (slash == NULL) {
        return -1;
    }
    *slash = '\0';
    if (snprintf(out, n, "%s/Resources", resolved) >= (int)n) {
        return -1;
    }
    return 0;
}

static void py_escape(const char *src, char *dst, size_t n) {
    size_t j = 0;
    for (size_t i = 0; src[i] != '\0' && j + 2 < n; i++) {
        if (src[i] == '\\' || src[i] == '\'') {
            dst[j++] = '\\';
        }
        dst[j++] = src[i];
    }
    dst[j] = '\0';
}

int main(int argc, char *argv[]) {
    (void)argc;
    (void)argv;
    char resources[PATH_MAX];
    if (bundle_resources(resources, sizeof(resources)) != 0) {
        fprintf(stderr, "Could not find the app Resources folder.\n");
        return 1;
    }

    Py_Initialize();
    if (!Py_IsInitialized()) {
        fprintf(stderr, "Could not start Python.\n");
        return 1;
    }

    char escaped[PATH_MAX * 2];
    py_escape(resources, escaped, sizeof(escaped));

    char code[PATH_MAX * 4];
    snprintf(
        code,
        sizeof(code),
        "import os, site, sys\n"
        "from pathlib import Path\n"
        "resources = Path('%s')\n"
        "venv = resources / 'venv'\n"
        "sites = sorted(venv.glob('lib/python*/site-packages'))\n"
        "if not sites:\n"
        "    raise SystemExit('The app is missing its Python packages.')\n"
        "site.addsitedir(str(sites[-1]))\n"
        "sys.path.insert(0, str(resources))\n"
        "python = venv / 'bin' / 'python'\n"
        "if python.exists():\n"
        "    sys.executable = str(python)\n"
        "os.chdir(str(resources))\n"
        "from cfstats.app import main\n"
        "main()\n",
        escaped
    );

    int rc = PyRun_SimpleString(code);
    if (Py_FinalizeEx() < 0) {
        return 120;
    }
    return rc == 0 ? 0 : 1;
}
