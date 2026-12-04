# 原位升级 HL.Q 的 16B 生产者/消费者测试

用 `+gqm-pair` 编译新 ABI 的 ELF，gfrun 用 `--gqm-pair-abi` 运行。两端必须选择同一版本：新旧指令使用同一 HL.Q 编码空间，新版删除了独立 QMT；旧 ELF 的机器字无法可靠地自动识别版本。

```asm
hl.qinit.inter        [base], config, ->status
hl.qpush.inter.rl     [base], low, high, ->status
hl.qpop.inter.aq      [base], ->status, low, high
hl.qrmncnt.inter      [base], ->status, count
```

PUSH 的两个数据源可以独立取 GPR 或 ClockHands。一项包含两个不同的 64 位值；POP 同时交付该项的 low 和 high。guest 用一条容量为 4 的数据队列让 Core 0–3 生产 24 个数据对，Core 4–7 消费。生产者在放行消费者前先填满队列，并检查再压一项返回 FULL。四个消费者各在收到一个停止对后退出。host 检查每个数据对的出现次数、高低字的对应关系、描述符后方的内存哨兵、8 个独立栈和 8 个完成字。描述符字段使用 gfrun/Sail 测试平台的布局。

这里的 `.inter` 复用已有 Scalar InterCore shareability carrier，让 8 个
Core 访问同一个普通内存队列域。`.rl` 和 `.aq` 分别约束 producer
发布前、consumer 取得队列项后的内存顺序。shareability、ordering 和
16B 元素宽度是三个独立属性。

```sh
python3 test/gqm_pair_fifo/run.py \
    --tool-bin "$LINX_TOOL_BIN" --gfrun "$GFRUN" --output "$RESULTS"
```

反汇编检查从 ELF 中独立抽取每条 PUSH/POP 的字段，防止汇编器与反汇编器同时把两个数据字段互换而掩盖错误。运行脚本使用三种首核调度顺序。
