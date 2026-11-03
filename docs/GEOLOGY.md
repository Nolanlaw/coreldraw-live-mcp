# 地质图件与数据入口

`plan_geological_diagram` 根据明确的地质数据生成可检查的 CorelDRAW 原生操作文件。
Agent 先读取并核对数据、单位和目标页面，再调用该工具；工具本身只生成 JSON，
不会修改打开的图稿。随后使用返回的 `operations_sha256`、`batch_size` 和
`apply_operation_file` 分批绘制，保存 CDR 并查看原生预览。

用户可以直接说：“把这组节理走向做成轴向玫瑰图，按 30° 分组，图层和文字保留可编辑”，
再提供数据文件或明确的数值。Agent 将数据整理为下列 JSON，输入和输出均使用本机绝对路径。
不要把示意数据当作实测数据，也不要从化探图形的形状直接推断唯一地质成因。

## 方向数据：玫瑰图

```json
{
  "kind": "rose",
  "azimuths": [15, 23, 38, 110, 192, 208],
  "config": {
    "azimuth_type": "axial",
    "bin_width_deg": 30,
    "proportional_to": "area",
    "title": "节理走向玫瑰图"
  }
}
```

`directional` 表示 360° 有向数据，`axial` 表示 180° 周期的无向轴线；轴向玫瑰图将每个观测镜像到对向，图上百分比以原始观测数 N 为分母。分组角度须整除相应周期。均匀相消时平均方向为未定义，不显示虚构方位。

## 地层柱

```json
{
  "kind": "stratigraphic_column",
  "units": [
    {"unit_id": "U1", "formation": "上段", "lithology": "Sandstone", "top_depth": 0, "bottom_depth": 2.5, "description": "中粒砂岩"},
    {"unit_id": "U2", "formation": "下段", "lithology": "Mudstone", "top_depth": 2.5, "bottom_depth": 5, "description": "灰色泥岩"}
  ],
  "config": {"depth_unit": "m", "scale_mm_per_unit": 8, "ruler_tick_interval": 1}
}
```

层位记录须有唯一 `unit_id`，深度向下增加，`top_depth` 小于 `bottom_depth`。
单位可选 `m` 或 `ft`，同一柱中的单位必须一致；脚尺数据请在每个层位和配置中都明确写 `ft`。
间断会保留为空白，重叠数据需要先核对。常见中英文岩性名称可映射到默认示意配色；
已知的项目图例可以通过各层 `fill_color_rgb` 指定，并优先于默认颜色。`grain_size_class` 或明确输入的 `weathering_resistance`
控制柱面宽度；没有数据时使用全宽。

## 稀土与微量元素

```json
{
  "kind": "ree",
  "samples": [{
    "sample_id": "S-001", "unit": "ppm", "rock_type": "样品",
    "analytes": {"La": 23.7, "Ce": "<0.05", "Sm": 14.8, "Eu": 5.63, "Gd": {"value": 19900, "unit": "ppb"}}
  }],
  "config": {"reference_model": "Chondrite_MS95", "title": "稀土配分"}
}
```

样品的 `unit` 为默认单位，单个元素可以覆盖为 `ppm`、`ppb` 或 `wt%`。缺失、非正值
和低于检出限的数值不会被伪造为可绘制的对数点，曲线在缺口处断开；分析元数据保留样品 ID、
原始数值、单位与检出限。`ree` 默认使用 `Chondrite_MS95`；`spider` 必须明确给出参考模型，
例如 `PM_SM89`。标准成分来自项目保留的 pyrolite 参考数据库导出，版本、原始文献和许可证
随源码记录。Eu/Eu* 使用归一化后的 Eu、Sm、Gd。

## 构造赤平投影

```json
{
  "kind": "stereonet",
  "features": [
    {"feature_id": "F1", "feature_type": "plane", "strike": 35, "dip": 55, "label": "断层 F1"},
    {"feature_id": "L1", "feature_type": "lineation", "trend": 110, "plunge": 30, "label": "线理 L1"}
  ],
  "config": {"projection": "equal_area", "hemisphere": "lower"}
}
```

走向采用右手定则；也可以提供 `dip_direction` 和 `dip`。若同时给出走向和倾向，两者必须一致。
当前提供下半球等面积或等角投影，结构面、极点、线理及文字均由可编辑原生对象组成。

## 操作文件交接

1. `plan_geological_diagram(source_path, destination_path)` 返回操作文件、元数据文件、哈希和批大小。默认不覆盖已有文件。
2. 在正确的 CorelDRAW 会话中绑定目标页面，按返回的 `batch_size` 和偏移量调用 `apply_operation_file`；每批使用稳定且不同的 `request_id`，超时先查状态。
3. 预览、保存 CDR、关闭并重新打开检查。元数据文件保留各图的输入语义和数值结果，可与原始数据一起留存。

图件采用页面左上角为原点、毫米为单位。同一页面添加多个同类型图件时，应在各自
`config.layer_prefix` 中指定不同前缀，避免图层和对象名称冲突。默认构图是可编辑的起点；
图例、符号规范、布局和专业解释应根据项目要求调整。
