# TCOLARGMAX

`TCOLARGMAX` 按行号递增顺序扫描每列，返回该列最大值对应的最小行索引。

## C++ 接口

当前 API 中可用的调用形式：

```cpp
template <is_tile_data_v tile_shape_out, is_tile_data_v tile_shape_in>
void TCOLARGMAX(tile_shape_out &dst, tile_shape_in &src);
```

### 支持的数据类型

支持FP32、FP16、BF16、S32、S16、S8、U32、U16、U8类型。



### 参数说明

| 参数 | 说明 |
| --- | --- |
| `dst` | 输出 Tile；成功调用后写入操作结果。 |
| `src` | 输入 Tile 或源数据。 |



## 使用要求

- Tile 类型必须满足接口模板约束；
- 数据类型、形状、有效区域、布局、容量和存储位置必须满足该操作要求；
- 输入 Tile 必须已初始化，输出 Tile 必须具有足够容量；
- 参数顺序必须与接口声明一致，不要添加接口未声明的操作数。

## 约束

该操作沿每列的行轴归约。输入有效 shape 为 `R x C`，输出逻辑 valid
shape 为 `1 x C`，输出元素是 U32 语义的行索引；输出 Tile dtype 必须为
`uint32_t`。

源和目的 Tile 使用相同布局。令 `C = src.GetValidCol()`，目的物理列数按以下规则确定。

| 布局 | U32 目的 Tile 的物理列数 |
| --- | --- |
| `BLayout::RowMajor` | 源 Tile 的物理列数，保留源行 pitch |
| `BLayout::CubeM16` | `align_up(C, 2)` |
| `BLayout::CubeM32` | `C` |

如果源有效列数是动态值，运行时检查其是否大于零、是否落在两边 Tile 的列范围内，
以及是否符合目的物理宽度和任何静态目的有效列数。非法值在发出 bundle 前触发 trap。
成功后，目的的动态有效维度更新为 `1 × C`。

源 Tile 的 allocated capacity 仅需满足通用 Tile allocation 规则；归约操作本身不额外施加 2048-byte 上限。

    操作数角色、数据类型组合、容量、PE mask 和 alias 必须符合上方约束；只能使用所选重载声明的操作数形式。

### 有效区域与 padding

| 项目 | 规则 |
| --- | --- |
| 有效元素 | 每列输出一个行索引，输出 valid shape 为 `1 x C`。 |
| 物理容量 / SizeCode | 只决定容量，不重新定义逻辑 shape。 |
| 输出 padding | 除非本操作明确规定填充值或传播规则，否则视为不可依赖。 |



## 默认值

 此页面列出的 C++ 形参没有默认实参；不要把省略某个操作数与传入零值视为等价。

### 编码字段和省略值

- 省略 `B.DATR` 时，padding 值使用 `Null`。
- `LB0`/`LB1`/`LB2` 描述**源 Tile** 几何（源的 `ValidCol`/`ValidRow`/物理列数），且必须与源 descriptor 完全一致；省略 `LB1` 时 `ValidRow=1`，省略 `LB2` 时物理列数等于 `ValidCol`。显式给出的维度不能为零。
- 列归约的 `LB1` 必须等于**源**的有效行数（即被归约的全部行数），不是目的的单行；目的是规则推导的 `1 x N`，不参与 B.DIM 编码。
- 显式 padding 编码 `00`、`01`、`10`、`11` 分别选择 `Zero`、`Max`、`Min`、`Null`。

`fixp::Options` 内部字段的默认值和合法组合见 [Options 指南](../../options.md)。

## 异常和边界行为

    类型不匹配、非法形状或布局、未初始化的输入、输出容量不足、非法 PE mask、错误的 Tile 位置或不合法的属性组合，会在编译期或执行前检查阶段被拒绝。`PE_MASK=0000` 时操作不产生状态或内存影响；非法调用不会发布部分输出或部分副作用。padding、alias、NaN/无穷值及 fault 行为以本页已经列出的约束和边界说明为准，未明确声明的状态不可依赖。

## 结果说明

    成功调用后，`TCOLARGMAX` 更新输出 Tile 的有效区域；输入 Tile 通常保持不变，输出 padding 和未明确声明的副作用不可依赖。若操作的约束或参数说明另有规定，以对应说明为准。

## Bundle 组成

开发者通常直接调用 C++ 接口，无需手工编写 bundle。下面保留对应汇编结构供核对：

```asm
BSTART.SFU TCOLARGMAX, DataType
B.DATR      PadValue (optional)
B.DIM       rValidCol, 0, ->LB0
B.DIM       rValidRow, 0, ->LB1  ; (optional)
B.DIM       rCol, 0, ->LB2  ; (optional)
B.IOT       SrcTile, mask=PE_MASK, last, ->DstTile<TSize>
BSTOP
```

## 使用示例

```cpp
#include <common/pto_tileop.hpp>

using namespace pto;
using InputGM = global_tensor<float, RowMajor<32, 32>>;
using OutputGM = global_tensor<uint32_t, RowMajor<1, 32>>;
using InputTile = Tile<Location::Vec, float, 32, 32, BLayout::RowMajor>;
using OutputTile = Tile<Location::Vec, uint32_t, 1, 32, BLayout::RowMajor>;
float src_data[32 * 32] = {};
uint32_t dst_data[32] = {};
InputGM src_global(src_data); OutputGM dst_global(dst_data);
InputTile src; OutputTile dst;
TLOAD(src, src_global);
TCOLARGMAX(dst, src);
TSTORE(dst_global, dst);
```

FP16 M16 源有 4 个物理列和 2 个有效列时，U32 结果使用 2 个物理列。

```cpp
#include <common/pto_tileop.hpp>

using namespace pto;
using Src = Tile<Location::Vec, __half, 16, 4, BLayout::CubeM16, 16, 2>;
using Dst = Tile<Location::Vec, uint32_t, 1, 2, BLayout::CubeM16, 1, 2>;

void reduce(Dst &dst, Src &src) {
  TCOLARGMAX(dst, src);
}
```

涉及标量、索引、scale 或 bias 的操作，请按上方实际重载替换示例参数。
