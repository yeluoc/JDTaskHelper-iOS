#ifndef JDPY_H
#define JDPY_H

#ifdef __cplusplus
extern "C" {
#endif

/* 初始化嵌入式 CPython 3.13（Python-Apple-support）。成功返回 0。 */
int jdpy_init(const char *stdlib_dir,
              const char *sitepkg_dir,
              const char *kit_dir,
              const char *runner_dir,
              const char *data_dir);

/* 调用 Python 模块里的函数（单字符串参数）。返回 malloc 的 UTF-8 JSON 字符串，调用方用 jdpy_free 释放。 */
char *jdpy_call(const char *module, const char *function, const char *arg);

/* 释放 jdpy_call 返回的内存。 */
void jdpy_free(char *ptr);

/* 最近一次初始化错误信息（可为空串）。 */
const char *jdpy_last_error(void);

int jdpy_ready(void);

#ifdef __cplusplus
}
#endif

#endif