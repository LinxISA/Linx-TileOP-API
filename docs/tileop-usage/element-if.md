# Element 区域迁移（0.59）

Clang/LLVM 已移除 element-for/element-if 区域框架。
`#pragma pto element for` 和旧别名 `#pragma linx elementwise` 会明确报错；
`TPARTELEMENT` 已删除，view metadata、typed element view 和 NORM view 能力宏不再提供。

逐元素循环、条件、活跃集合、重汇合、布局及临时结果应由上层结构化语言编译器完成。
交给 LLVM 的操作须包含明确的 Tile 输入/输出、PE_MASK、支持的
GPR/PredicateCell ExecutionMask，以及数据和副作用依赖。

`ElementTile` 仍是独立存储形状；`TPARTVIEW`、`TileArray`、`TASSEMBLY`、
显式 Tile 算术、比较、`TSEL`、索引 gather/scatter 和原子接口继续保留。
例如原来的逐元素 `x ^= 1` 可使用 `TXORS(dst, src, uint32_t{1})`。
逐元素 if 应先生成显式谓词，再调用操作支持的执行 mask 或 `TSEL`。
访存必须使用带 mask 的访存接口来抑制 inactive 访问和异常；事后选择结果不能替代它。

层级装配示例 `ElementHierarchicalAssembly.cpp` 使用显式 `TLOAD`，
替代原来的 pragma 装配示例。复杂的嵌套动态循环交由上层编译器生成，
LLVM 不再从普通 C++ 循环中恢复区域。普通 C++ `if/for` 保持普通语义。

详细接口边界见相邻 LLVM 的 `llvm/docs/PTOElementFor.rst`；
底层 mask 的 inactive 值、数值状态、发布、原子次数和生命周期遵守各操作原合同。
