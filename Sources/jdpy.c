#include "jdpy.h"

#include <Python.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_ready = 0;
static char g_err[600] = "";

const char *jdpy_last_error(void) { return g_err; }
int jdpy_ready(void) { return g_ready; }

static void set_err(const char *a, const char *b) {
    snprintf(g_err, sizeof(g_err), "%s%s", a ? a : "", b ? b : "");
}

static int add_path(PyConfig *config, const char *path) {
    if (!path || !path[0]) return 0;
    wchar_t *w = Py_DecodeLocale(path, NULL);
    if (!w) return -1;
    PyStatus st = PyWideStringList_Append(&config->module_search_paths, w);
    PyMem_RawFree(w);
    return PyStatus_Exception(st) ? -1 : 0;
}

int jdpy_init(const char *stdlib_dir,
              const char *sitepkg_dir,
              const char *kit_dir,
              const char *runner_dir,
              const char *data_dir) {
    if (g_ready) return 0;
    g_err[0] = '\0';

    PyPreConfig pre;
    PyPreConfig_InitPythonConfig(&pre);
    pre.utf8_mode = 1;
    pre.isolated = 1;
    PyStatus st = Py_PreInitialize(&pre);
    if (PyStatus_Exception(st)) {
        set_err("preinit: ", st.err_msg ? st.err_msg : "failed");
        return 1;
    }

    PyConfig config;
    PyConfig_InitPythonConfig(&config);
    config.isolated = 1;
    config.use_environment = 0;
    config.install_signal_handlers = 0;
    config.write_bytecode = 0;
    config.buffered_stdio = 0;
    config.parse_argv = 0;
    config.dev_mode = 0;
    config.safe_path = 1;
    config.user_site_directory = 0;

    char *argv[2] = {"jdhelper", NULL};
    st = PyConfig_SetBytesArgv(&config, 1, argv);
    if (PyStatus_Exception(st)) {
        PyConfig_Clear(&config);
        set_err("argv: ", st.err_msg ? st.err_msg : "failed");
        return 2;
    }

    if (stdlib_dir && stdlib_dir[0]) {
        char dynload[1024];
        snprintf(dynload, sizeof(dynload), "%s/lib-dynload", stdlib_dir);
        config.module_search_paths_set = 1;
        add_path(&config, sitepkg_dir);
        add_path(&config, stdlib_dir);
        add_path(&config, dynload);
        add_path(&config, runner_dir);
        add_path(&config, kit_dir);
        PyConfig_SetBytesString(&config, &config.home, stdlib_dir);
    }

    st = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(st)) {
        set_err("init: ", st.err_msg ? st.err_msg : "failed");
        return 3;
    }

    /* 释放 GIL，后续任意线程通过 PyGILState_Ensure / jdpy_call 进入解释器 */
    PyEval_SaveThread();
    g_ready = 1;
    return 0;
}

static void sanitize_json_text(const char *src, char *dst, size_t cap) {
    size_t j = 0;
    if (!src) { if (cap) dst[0] = '\0'; return; }
    for (size_t i = 0; src[i] && j + 2 < cap; i++) {
        unsigned char c = (unsigned char)src[i];
        if (c == '"') dst[j++] = '\'';
        else if (c == '\\') dst[j++] = '/';
        else if (c == '\n' || c == '\r' || c == '\t') dst[j++] = ' ';
        else if (c < 0x20) dst[j++] = ' ';
        else dst[j++] = (char)c;
    }
    dst[j] = '\0';
}

static char *dup_str(const char *s) {
    if (!s) s = "";
    size_t n = strlen(s);
    char *p = (char *)malloc(n + 1);
    if (p) memcpy(p, s, n + 1);
    return p;
}

static char *error_json(const char *msg) {
    char clean[1200];
    sanitize_json_text(msg, clean, sizeof(clean));
    char buf[1400];
    snprintf(buf, sizeof(buf), "{\"ok\":false,\"error\":\"%s\"}", clean);
    return dup_str(buf);
}

char *jdpy_call(const char *module, const char *function, const char *arg) {
    if (!g_ready) return error_json("python not initialized");
    PyGILState_STATE gil = PyGILState_Ensure();
    char *out = NULL;

    PyObject *mod = PyImport_ImportModule(module);
    if (!mod) {
        PyObject *ptype = NULL, *pvalue = NULL, *ptb = NULL;
        PyErr_Fetch(&ptype, &pvalue, &ptb);
        PyErr_Clear();
        PyObject *s = pvalue ? PyObject_Str(pvalue) : NULL;
        const char *msg = s ? PyUnicode_AsUTF8(s) : "import failed";
        char buf[600];
        snprintf(buf, sizeof(buf), "import %s: %s", module, msg ? msg : "failed");
        out = error_json(buf);
        Py_XDECREF(s);
        Py_XDECREF(ptype); Py_XDECREF(pvalue); Py_XDECREF(ptb);
        PyGILState_Release(gil);
        return out;
    }

    PyObject *fn = PyObject_GetAttrString(mod, function);
    Py_DECREF(mod);
    if (!fn || !PyCallable_Check(fn)) {
        PyErr_Clear();
        Py_XDECREF(fn);
        char buf[260];
        snprintf(buf, sizeof(buf), "attribute %s not callable in %s", function, module);
        out = error_json(buf);
        PyGILState_Release(gil);
        return out;
    }

    PyObject *args = Py_BuildValue("(ss)", function, arg ? arg : "{}");
    PyObject *res = args ? PyObject_CallObject(fn, args) : NULL;
    Py_XDECREF(args);
    Py_DECREF(fn);

    if (!res) {
        PyObject *ptype = NULL, *pvalue = NULL, *ptb = NULL;
        PyErr_Fetch(&ptype, &pvalue, &ptb);
        PyErr_Clear();
        PyObject *s = pvalue ? PyObject_Str(pvalue) : NULL;
        const char *msg = s ? PyUnicode_AsUTF8(s) : "call failed";
        char buf[600];
        snprintf(buf, sizeof(buf), "call %s: %s", function, msg ? msg : "failed");
        out = error_json(buf);
        Py_XDECREF(s);
        Py_XDECREF(ptype); Py_XDECREF(pvalue); Py_XDECREF(ptb);
        PyGILState_Release(gil);
        return out;
    }

    PyObject *str = NULL;
    if (PyUnicode_Check(res)) {
        Py_INCREF(res);
        str = res;
    } else {
        str = PyObject_Str(res);
    }
    if (str) {
        const char *utf8 = PyUnicode_AsUTF8(str);
        out = dup_str(utf8 ? utf8 : "");
        Py_DECREF(str);
    } else {
        PyErr_Clear();
        out = dup_str("{\"ok\":false,\"error\":\"python result not stringable\"}");
    }
    Py_DECREF(res);
    PyGILState_Release(gil);
    return out;
}

void jdpy_free(char *ptr) { free(ptr); }