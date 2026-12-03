# TIMG2COL

`TIMG2COL` 从 GM feature-map 按打包参数提取窗口，并直接物化为 Local CUBE。

## C++ 接口

当前 API 中可用的调用形式：

```cpp
// 直接物化为 Local CUBE（ND/NHWC 源寻址；ND2M16/ND2M32 布局）
template <is_tile_data_v tile_shape_out, is_global_data_v gm_shape>
void TIMG2COL(tile_shape_out &dst, gm_shape &src, TIMG2COLParams params);

template <is_tile_data_v tile_shape_out, is_global_data_v gm_shape>
void TIMG2COL(tile_shape_out &dst, gm_shape &src,
              uint64_t param0, uint64_t param1, uint64_t param2);

// 协作形式：LB1 携带核心级总行数（1..128），destination 为每-PE 分片
template <is_tile_data_v tile_shape_out, is_global_data_v gm_shape>
void TIMG2COL(tile_shape_out &dst, gm_shape &src,
              uint64_t param0, uint64_t param1, uint64_t param2,
              size_t groupRows);

// SharedND 输出（issue #194）：SourceOrder=NORM（ND/NHWC 源寻址）或
// DN2ND（DN/NCHW 源寻址）；发布到 RowMajor Shared parent
template <LayoutCvtEnum SourceOrder = NORM, is_tile_data_v shp,
          is_global_data_v gm_shape>
void TIMG2COL(SharedTile<shp> &dst, gm_shape &src, TIMG2COLParams params);

// 单-issuer Shared 变体：一个 PE 位掩码的 B.IOS 直接发布完整 parent，
// 不需要 B.ASSEMBLE 世代协议
template <LayoutCvtEnum SourceOrder = NORM, is_tile_data_v shp,
          is_global_data_v gm_shape>
void TIMG2COL_SPART(SharedTile<shp> &dst, gm_shape &src,
                    TIMG2COLParams params, unsigned PEMask);
```

### 支持的数据类型

按 PTO ISA 0.58.6，TIMG2COL 的 `TileDataType` 合法集合为：

```text
FP32, TF32, HF32, FP16, BF16,
HiF8, E4M3, E5M2, E8M0,
S32, S16, S8, U32, U16, U8
```

上述是 ISA 合法集合；本仓库 C++ wrapper 是否为每一种类型提供可调用重载，
仍以头文件和编译测试为准。



### 参数说明

| 参数 | 说明 |
| --- | --- |
| `dst` | 输出 Tile；Local 输出仅在非空分片 PE 上产生可消费的结果。 |
| `src` | GM feature-map 基址。 |
| `param0` | 输入尺寸、Cin 和 kernel 尺寸的打包参数字。 |
| `param1` | padding、dilation、stride 和扩展控制的打包参数字。 |
| `param2` | 输出 row/column 起始位置的打包参数字。 |

三个参数字按 PTO `Timg2col Parameters` contract 解码：

| 字段 | 范围 |
| --- | --- |
| `input_h`, `input_w`, `cin` | encoded `0..65535`; contract requires nonzero |
| `kernel_h`, `kernel_w` | encoded `0..255`; contract requires nonzero |
| `pad_top/left/bottom/right` | `0..255` |
| `dilation_h`, `dilation_w` | encoded `0..31`; contract requires nonzero |
| `conv_stride_h`, `conv_stride_w` | encoded `0..63`; contract requires nonzero |
| `row_start`, `col_start` | `0..2^32-1` |

基础参数 contract 要求 `ParamVersion[58:55]=0`、
`ExtensionClass[62:59]=0`，并且 `ParamGPR1[54]` 与 `[63]` 必须为零。
参数字中的编码字段虽然可表达零，基础 TIMG2COL shape contract 不接受零的
输入尺寸、kernel、dilation 或 stride。



## 使用要求

- Tile 类型必须满足接口模板约束；
- 数据类型、形状、有效区域、布局、容量和存储位置必须满足该操作要求；
- 输入 Tile 必须已初始化，输出 Tile 必须具有足够容量；
- 参数顺序必须与接口声明一致，不要添加接口未声明的操作数。

### Local 输出的协作与消费契约（issue #323）

三个 Local 重载均为强制内联接口，避免 wrapper 返回时通过普通 C++ ABI
在所有 PE 上保存输出。零行 PE 不分配 Local Tile，也没有 GM 读取、payload
写入或 definedness 效果，因此不能读取、存储或将其 `dst` 传给后续 Tile 操作。
四个 PE 仍必须执行 `TIMG2COL`，保持 `mask=1111`；不能用分片判断跳过 producer。

按 `BundleTIMG2COLValidRowForOutput`，令 `M` 为 M16 的 16 或 M32 的 32，
`R` 为实际传入 `LB1` 的核心总行数，各 PE 的有效行数为：

```text
peRows = max(0, min(M, R - pe * M))
```

以上公式采用数学整数运算。`groupRows` 是 `size_t`，应在减法前检查范围：

```cpp
const size_t start = static_cast<size_t>(get_thread_idx()) * M;
const size_t remaining = groupRows > start ? groupRows - start : 0;
const size_t peRows = remaining < M ? remaining : M;
```

| Local 调用形式 | producer 核心总行数 R（LB1） | consumer 的本 PE 有效行数 |
| --- | --- | --- |
| params / 三 word 基础重载 | `dst.GetValidRow()`，四 PE 必须一致 | 由 R 和 PE id 计算，只在非空分片消费 |
| 显式 `groupRows` 重载 | `groupRows`，四 PE 必须一致 | `dst(peRows)` 可记录各 PE 不同的分片行数 |

不要给基础重载传入 `dst(peRows)`：这会让 LB1 在各 PE 上不一致，空分片
甚至会传入非法的核心总行数 0。尾分片的 GM 偏移和有效范围必须匹配实际行数。
另见 [Options 指南](../tileop-usage/options.md#local-timg2col)。

强制内联只消除这三个 API wrapper 的调用边界。用户自定义 `noinline` helper、
结果跨调用保存以及寄存器压力引起的 spill 仍需要编译器的 per-PE definedness/ABI
支持，见 [LLVM issue #164](https://github.com/LinxISA/llvm-project/issues/164)。
不得依赖提高全局 inline threshold 来替代此契约。

## 约束

输入与输出的 Tile location、layout、dtype、物理 shape 和 valid region 必须满足该操作的 逐项规则；除非本页明确允许，不应假定可原地执行或允许 alias。

    操作数角色、数据类型组合、容量、PE mask 和 alias 必须符合上方约束；只能使用所选重载声明的操作数形式。

### 有效区域与 padding

| 项目 | 规则 |
| --- | --- |
| 有效元素 | 输出 valid region 由布局、偏移或拼接描述符计算；物理 padding 不等于有效数据。 |
| 物理容量 / SizeCode | 只决定容量，不重新定义逻辑 shape。 |
| 输出 padding | 除非本操作明确规定填充值或传播规则，否则视为不可依赖。 |



## 默认值

参数字必须显式提供；各字段的位分配见 PTO 的 TIMG2COL parameter contract。

### 编码字段和省略值

- `LB0` 给出 `ValidCol`，必须存在且非零；`LB1`/`LB2` 分别给出 `ValidRow`/
  `TotalCol`，三者都必须非零。`ValidCol <= TotalCol`，且 `ValidCol`、
  `TotalCol`、`col_start` 都必须按该 dtype 的 C0 元素数对齐。`row_start + ValidRow`
  不能超过输出窗口数，`col_start + ValidCol` 不能超过有效 K 范围。
- 省略 `B.IOR` 时使用本操作规定的寄存器或控制默认值；显式编码为零表示实际的零值，不等同于省略该描述符。

`fixp::Options` 内部字段的默认值和合法组合见 [Options 指南](../tileop-usage/options.md)。

## 异常和边界行为

    类型不匹配、非法形状或布局、未初始化的输入、输出容量不足、非法 PE mask、错误的 Tile 位置或不合法的属性组合，会在编译期或执行前检查阶段被拒绝。TIMG2COL 的协作 bundle 要求 `PE_MASK=1111`；某个 PE 的 `ValidRow` 可以为零，但这不等同于把整个 bundle 的 mask 设为 `0000`。非法调用不会发布部分输出或部分副作用。padding、alias、NaN/无穷值及 fault 行为以本页已经列出的约束和边界说明为准，未明确声明的状态不可依赖。

## 结果说明

    成功调用后，`TIMG2COL` 更新输出 Tile 的有效区域；输入 Tile 通常保持不变，输出 padding 和未明确声明的副作用不可依赖。若操作的约束或参数说明另有规定，以对应说明为准。

## Bundle 组成

开发者通常直接调用 C++ 接口，无需手工编写 bundle。下面保留对应汇编结构供核对：

```asm
BSTART.TIMG2COL DataType
    B.DATR       ND2M32, DTYPE_NONE, Zero  // Local CUBE_M32 conversion
B.DIM       rValidCol, 0, ->LB0
B.DIM       rValidRow, 0, ->LB1
B.DIM       rTotalCol, 0, ->LB2
B.IOR       GMBase, zero, zero, []
B.IOR       ParamGPR0, ParamGPR1, ParamGPR2, []
B.IOT       mask=1111, last, ->DstTile<TSize>
BSTOP
```

## SharedND 输出与 NCHW（issue #194）

直接 Local 输出由 schema 固定为 `ND2M16`/`ND2M32` 转换布局，即 **ND（NHWC）源寻址**
（`spatial*Cin + channel`）。NCHW 源需要 **DN 寻址**（`channel*H*W + spatial`），
规范将该寻址唯一地路由到 SharedND 输出：

| SourceOrder | B.DATR 布局 | GM 寻址 | 适用源布局 |
| --- | --- | --- | --- |
| `NORM` | `NORM` | `spatial*Cin + channel` | NHWC |
| `DN2ND` | `DN2ND` | `channel*H*W + spatial` | NCHW |

- 四-PE 协作形式（`mask=1111` 的 `B.IOS`）要求调用方按 ASL 世代协议补发
  各 PE 的 `B.ASSEMBLE`（INIT/MIDDLE/LAST 阶段），当前封装不代发——需要
  分段写入时请改用单-issuer 变体或自行编码。
- 单-issuer 变体 `TIMG2COL_SPART` 接受恰含一个 PE 位的掩码，一条
  `B.IOS` 直接发布完整 parent，无 `B.ASSEMBLE`。
- `TIMG2COL_SPART` 为强制内联接口。`SharedTile` 是架构 Shared 寄存器句柄，
  不得通过普通 C++ 函数 ABI 传递；调用保持内联后，句柄直接绑定 Shared
  寄存器，不会生成 Shared 与 GPR 之间的 copy 或伪 spill。

`B.DATR.Layout=29` 和 `31` 是 direct Local `CUBE_M32`/`CUBE_M16` layout
selector；它们不能与 Shared `NORM`/`DN2ND` 的 source-order conversion selector
混为一谈。Shared cooperative output 仍必须使用 `B.IOS`、`PE_MASK=1111`，并按
`INIT → MIDDLE* → LAST` 紧邻 binder 发出 `B.ASSEMBLE`。

## 使用示例

以下完整函数使用 NHWC `[1,16,8,3]` 输入、1×1 kernel、无 padding、
单位 dilation 和 stride。四个 PE 传入相同的输入指针和 producer 参数。
第一例只由 PE0 存储；第二例的 17 行由 PE0/PE1 分别存储 16/1 行。
输入至少有 384 个 float，两例的输出分别至少有 128/136 个 float。
required 编译测试直接提取本代码块。

```cpp
#include <common/pto_tileop.hpp>
using namespace pto;

constexpr TIMG2COLParams exampleParams{
    16ULL | (8ULL << 16) | (3ULL << 32) | (1ULL << 48) | (1ULL << 56),
    (1ULL << 32) | (1ULL << 37) | (1ULL << 42) | (1ULL << 48), 0};
static_assert(is_timg2col_params_base_legal(exampleParams));
using FeatureGM = global_tensor<float, RowMajor<128, 3>>;

extern "C" void example_pe0(float *input, float *output) {
  FeatureGM src(input);
  global_tensor<float, RowMajor<16, 8>> out(output);
  CubeTileM16<float, 16, 8> dst;
  TIMG2COL(dst, src, exampleParams);
  if (get_thread_idx() == 0)
    TSTORE(out, dst);
}

extern "C" void example_tail17(float *input, float *output) {
  constexpr size_t M = 16;
  constexpr size_t groupRows = 17;
  FeatureGM src(input);
  const size_t start = static_cast<size_t>(get_thread_idx()) * M;
  const size_t remaining = groupRows > start ? groupRows - start : 0;
  const size_t peRows = remaining < M ? remaining : M;
  CubeTileM16<float, 16, 8, DYNAMIC, 8> dst(peRows);
  TIMG2COL(dst, src, exampleParams.param0, exampleParams.param1,
           exampleParams.param2, groupRows);
  if (peRows != 0) {
    global_tensor<float, RowMajor<DYNAMIC, 8>> out(output + start * 8, peRows);
    TSTORE(out, dst);
  }
}
```

NCHW 源的 SharedND 用法见上节；同样必须传入非零 dilation/stride，
不能将 `param1=0` 作为默认值。

涉及不同输入尺寸、padding、stride、dilation 或起始位置时，请按
TIMG2COL parameter contract 重新打包三个参数字，而不是使用旧的二维位置参数。
