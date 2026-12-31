# Modified for the CorelDRAW 2019 local fork; see CHANGELOG.md.
"""Typed operation contract. Validate the entire batch before touching Corel."""
from __future__ import annotations

import sys
import types

from typing import Annotated, Literal, Union
from pydantic import Field, TypeAdapter, model_validator, field_validator
from core.contract_base import Bounds, Model, Target, Line, Cubic, Subpath, ParagraphText
from core.node_topology import (
    NodeDelete, SegmentAddNode, NodeBreak, NodesJoin, SubPathReverse, SubPathSetClosed, NodeFillet,
    NodeChamfer,
)
from core.bitmaps import RasterizeVector, ResampleBitmap, ConvertBitmapMode, CropBitmap
from core.advanced_fills import PatternFill, CopyFill, SpotFill
from core.mesh_fills import CreateMeshFill, SetMeshGrid, SetMeshTransparency
from core.mesh_nodes import SetMeshNodes
from core.artistic_media import CreateCalligraphicStroke
from core.artistic_media_edit import SetCalligraphicStroke
from core.special_fills import HatchFill, TextureFill, PostScriptFill
from core.text_flow import LinkFrames, UnlinkFrame
from core.codes import CodeSymbol
from core.dimensions import CreateLinearDimension, CreateAngularDimension, SetDimensionOptions, DetachDimension
from core.text_path import FitTextToPath, TextPathOptions, DetachTextFromPath
from core.clones import CreateClone, SetCloneLinks, RestoreCloneLinks
from core.symbols import DefineSymbol, CreateSymbolInstance, DetachSymbol
from core.repetition import StepRepeat
from core.layout import LayerRename, LayerDelete, LayerOrder, DocumentBackground
from core.pages import DuplicatePage, DeletePage, MovePage, ReorderPages
from core.master_conversion import LayerMaster
from core.paragraph_formatting import ParagraphFormat
from core.paragraph_effects import ParagraphEffect, validate_effect_paragraphs
from core.named_styles import (
    NamedStyleCreate, NamedStyleApply, NamedStyleFill, NamedStyleRename, NamedStyleDelete, ColorStyleCreate,
    ColorStyleApply, ColorStyleUpdate, ColorStyleRename, ColorStyleDelete,
)
from core.tables import (
    CreateTable, SetTableCellText, InsertTableRow, DeleteTableRow, SetTableRowHeight, InsertTableColumn,
    DeleteTableColumn, SetTableColumnWidth, MergeTableCells, UnmergeTableCells, SplitTableCell,
    SetTableCellMargins, SetTableCellFill, SetTableCellAlignment, DistributeTableRows,
    DistributeTableColumns,
)
from core.contract_defs import effects, text_paint, geometry, pdf
from core.contract_defs.effects import (
    Contour, RGB, BlendEffect, LensEffect, EnvelopeEffect, ExtrudeEffect, ShadowEffect, DistortionOrigin,
    PushPullEffect, ZipperEffect, TwisterEffect, PerspectiveEffect, EffectSelection, EffectParameterChange,
    ShadowChange, DistortionChange, PushPullChange, ZipperChange, TwisterChange, PerspectiveChange,
    ContourChange, BlendChange, ExtrudeChange, EnvelopeChange, LensChange, EffectLifecycle,
)
from core.contract_defs.text_paint import (
    CreateText, TextContent, TextStyle, Fill, Outline, GradientStop, Gradient, Transparency,
)
from core.contract_defs.geometry import (
    CreatePrimitive, CreateArc, NodeMove, NodeType, SetBounds, Move, Resize, Duplicate, Flip, Skew, Order,
    LayerFlags, Polygon, Spiral, Rotate, PowerClipAdd, PowerClipExtract, Ungroup, Align, Delete, CreateCurve,
    EditCurve, Layer, MoveToLayer, ImportBitmap, TraceBitmap, BooleanShape, Group, Port, Connector,
    ConnectorPorts, AppendPage,
)
from core.contract_defs.pdf import PDFOptions

Operation = Annotated[Union[
    CreatePrimitive, CreateText, TextContent, TextStyle, SetBounds, Move, Resize,
    Fill, Outline, Rotate, Delete, CreateCurve, EditCurve, Layer, MoveToLayer, ImportBitmap, TraceBitmap, BooleanShape,
    Group, Connector, ConnectorPorts, AppendPage,DuplicatePage,DeletePage,MovePage,ReorderPages,
    Gradient,Transparency,Duplicate,Flip,Skew,Order,LayerFlags,Polygon,Spiral,
    PowerClipAdd,PowerClipExtract,Ungroup,Align,
    CreateArc,NodeMove,NodeType,Contour,BlendEffect,LensEffect,EnvelopeEffect,ExtrudeEffect,
    ShadowEffect,PushPullEffect,ZipperEffect,TwisterEffect,PerspectiveEffect,
    ShadowChange,PushPullChange,ZipperChange,TwisterChange,PerspectiveChange,
    ContourChange,BlendChange,ExtrudeChange,EnvelopeChange,LensChange,EffectLifecycle,
    NodeDelete,SegmentAddNode,NodeBreak,NodesJoin,SubPathReverse,SubPathSetClosed,NodeFillet,NodeChamfer,
    RasterizeVector,ResampleBitmap,ConvertBitmapMode,CropBitmap,
    PatternFill,CopyFill,SpotFill,CreateMeshFill,SetMeshGrid,SetMeshTransparency,SetMeshNodes,CreateCalligraphicStroke,SetCalligraphicStroke,
    HatchFill,TextureFill,PostScriptFill,
    LinkFrames,UnlinkFrame,CodeSymbol,
    CreateLinearDimension,CreateAngularDimension,SetDimensionOptions,DetachDimension,
    FitTextToPath,TextPathOptions,DetachTextFromPath,
    CreateClone,SetCloneLinks,RestoreCloneLinks,
    DefineSymbol,CreateSymbolInstance,DetachSymbol,
    StepRepeat,
    CreateTable,SetTableCellText,InsertTableRow,DeleteTableRow,SetTableRowHeight,
    LayerRename,LayerDelete,LayerOrder,DocumentBackground,
    LayerMaster,
    ParagraphFormat,
    NamedStyleCreate,NamedStyleApply,NamedStyleFill,NamedStyleRename,NamedStyleDelete,
    ColorStyleCreate,ColorStyleApply,ColorStyleUpdate,ColorStyleRename,ColorStyleDelete,
    InsertTableColumn,DeleteTableColumn,SetTableColumnWidth,MergeTableCells,
    UnmergeTableCells,SplitTableCell,SetTableCellMargins,SetTableCellFill,
    SetTableCellAlignment,DistributeTableRows,DistributeTableColumns,
], Field(discriminator="op")]
BATCH = TypeAdapter(list[Operation])


def validate_batch(operations):
    if not isinstance(operations, list) or not 1 <= len(operations) <= 250:
        raise ValueError("A batch needs 1..250 operations")
    return [item.model_dump(exclude_none=True) for item in BATCH.validate_python(operations)]

_CHILDREN = (
    effects, text_paint, geometry, pdf,
)


class _FacadeModule(types.ModuleType):
    """Keep the historical patch points shared by all implementation modules."""

    def __setattr__(self, name, value):
        if not name.startswith("__"):
            for child in _CHILDREN:
                if name in vars(child):
                    setattr(child, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _FacadeModule
