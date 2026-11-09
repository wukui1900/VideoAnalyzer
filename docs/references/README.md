# Intel 原站参考资料

本目录保存用户要求纳入仓库的 Intel 原始指南，用于功能和界面对照。

| 字段 | 核验结果 |
|---|---|
| 文件 | [Intel Video Pro Analyzer User Guide 2.3.0](intel-video-pro-analyzer-user-guide-2.3.0.pdf) |
| 发布方 | Intel Corporation |
| 原站页面 | <https://www.intel.com/content/www/us/en/content-details/671486/intel-video-pro-analyzer-user-guide.html> |
| 页面中的下载链接 | <https://cdrdv2.intel.com/v1/dl/getContent/671486?fileName=intelvideoproanalyzeruserguide.pdf> |
| 下载后的最终地址 | <https://cdrdv2-public.intel.com/671486/intelvideoproanalyzeruserguide.pdf> |
| 获取日期 | 2026-11-09 |
| HTTP 核验 | 原站页面 200；跟随页面下载链接后 PDF 200 |
| 文件大小 | 9,098,564 字节 |
| 内容版本 | 封面 Version 2.3.0；修订记录最后一项日期 2016-07-18（p3） |
| 页数 | 150；本文档的印刷页码与 PDF 页序一致 |
| SHA-256 | `5c44b55634b47bfa3e3c0868eb74821f673d9e53c1646d8b782c3d110ea05ecf` |

页面下载链接会重定向到上面的 Intel 公共分发地址；两个下载入口取得的文件校验值一致。
存储对象的 Last-Modified 为 2024-10-17，PDF 元数据修改日期为 2020-04-28，
这两个时间不代表指南的产品版本更新到 2024 或 2020。功能对照以封面、修订记录和正文为准。

仓库保存原始下载文件，字节校验值与官方分发文件一致，保留原有版权页。
该第三方文档的版权和商标归 Intel 及各权利人；仓库代码的 MIT 许可不重新许可此文件。

在仓库根目录验证：

```sh
cd docs/references
sha256sum -c SHA256SUMS
```

基于该指南的当前状态见 [功能对标矩阵](../intel-vpa-feature-matrix.md)，
下一阶段的范围、依赖及验收标准见 [界面与功能完善计划](../intel-vpa-gap-plan.md)。
