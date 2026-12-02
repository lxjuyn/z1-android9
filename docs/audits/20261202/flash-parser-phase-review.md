# MTK刷写结果解析器阶段修复（2026-12-02）

状态：HOST_VERIFIED；未连接设备、未启动真实mtkclient/flash/UART、未git提交。
只修改根tools与仓库scripts下的flash_result_parser.sh、test_flash_with_retry.py两对文件。
改前四文件备份：`BACKUP_PATH.txt`。

## 缺陷与修复

1. 原tools版本无条件去掉整条`Preloader - Status: Handshake failed, retrying...`，包括DA或写入已开始后的错误；失败文本后再打印完成行可被误报成功。
2. 当前本地mtk_preloader.py:167调用logger.error；gui_utils.py:159的ColorFormatter额外打印独立`Preloader`行，并加入`[LIB]: `。旧no-connection白名单只认无LIB形式，纯等待也可能被当作连接状态未知而触发回滚。
3. 新failed解析按日志顺序：初始化retry只在DA/I/O前可恢复，必须随后见到完整`Port - Device detected :)`；未恢复的retry即使尾随完成行也失败；一旦开始DA上传、命令、读写或格式化，retry不能被之后detection洗掉。其它真实failure/Sync error/USBError仍失败。
4. 新connected解析仅接受已知纯等待提示；logger独立行只能与下一行完整retry精确配对，孤立/截断/未知行保持“已连接或未知”，不归为干净未连接。这样保留已有保守回滚边界。
5. 运行tools与仓库scripts内容逐字节相同，wrapper本体未改。

## 证据

- 新33项测试跑旧tools解析器：16个失败断言（含subtests），日志before-red.log。
- 修复后tools：33项，32通过/1跳过，4.772秒，tools-green.log。
- 同步后仓库scripts：33项，32通过/1跳过，4.337秒，repo-green.log。
- 唯一skip为可选`/tmp/flash_v12.log`缺失；所有新增阶段/格式/模拟回滚用例通过。
- 实际加载本机gui_utils.ColorFormatter生成纯日志（不创建MTK/USB对象），得到real-formatter-idle.log：新解析器将纯等待判为未连接；加新的detection+DA+完整erase后判成功。gui_utils.py SHA256为6de2aa3bf9c37aae96181b0d912c04f658ff91969780b90d9709698d8a9a362e。
- bash -n、Python AST、指定文件git diff --check及两处cmp通过。
- 模拟wrapper始终复制到tempdir，并强制替换mtk路径及Python路径；未执行真实后端。

新增覆盖包括：无设备等待、无LIB/带LIB格式、初次/再次连接后retry无新握手、延迟连接成功、DA及读/写/擦除后的retry、后来的detection不得掩盖、真实握手失败、logger截断、写完成伪阳性必须回滚及纯等待不得回滚。

## 范围边界

这只验证日志判定与mockwrapper的动作选择，不证明USB权限/热插拔、实际硬件擦写或回滚已成功。没有修改刷写超时、真实操作参数或镜像。tools/z1_chunked_flash.py仅作为语义参考，本次未修改；它的retry格式与设备初始错误恢复策略仍须按独立变更处理。

最终SHA256见 hashes.json；本报告与四文件及测试日志归档到下述archive。
