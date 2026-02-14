"""
API routes for Network Advisor floorplan management (multi-floor)
"""
import logging
import uuid
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Query
from fastapi.responses import FileResponse
from sqlalchemy import select, delete
from PIL import Image

from shared.database import get_database
from tools.network_advisor.database import (
    AdvisorFloorplan,
    AdvisorApPlacement,
    AdvisorRecommendedPlacement,
    EnvironmentProfile,
)
from tools.network_advisor.models import (
    FloorplanResponse,
    ApPlacementResponse,
    ApPlacementBatchSave,
    RecommendationRequest,
    RecommendedPlacementResponse,
    RecommendExplainResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/advisor/floorplan", tags=["floorplan"])

UPLOAD_DIR = Path("./data/advisor")
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB
ALLOWED_TYPES = {"image/png", "image/jpeg", "image/webp"}


def _ensure_upload_dir():
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def _fp_to_response(fp: AdvisorFloorplan) -> FloorplanResponse:
    return FloorplanResponse(
        id=fp.id,
        floor_number=fp.floor_number,
        floor_label=fp.floor_label,
        square_feet=fp.square_feet,
        filename=fp.filename,
        content_type=fp.content_type,
        width=fp.width,
        height=fp.height,
        file_size=fp.file_size,
        uploaded_at=fp.uploaded_at.isoformat() if fp.uploaded_at else None,
    )


# ------------------------------------------------------------------
# Upload / CRUD
# ------------------------------------------------------------------


@router.post("/upload", response_model=FloorplanResponse)
async def upload_floorplan(
    file: UploadFile = File(...),
    floor_number: int = Form(1),
    floor_label: Optional[str] = Form(None),
    square_feet: Optional[int] = Form(None),
):
    """Upload a floorplan image for a specific floor. Replaces existing for that floor."""
    if file.content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid file type '{file.content_type}'. Allowed: PNG, JPEG, WebP.",
        )

    contents = await file.read()
    if len(contents) > MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="File exceeds 10MB limit.")

    import io
    try:
        img = Image.open(io.BytesIO(contents))
        img.verify()
        img = Image.open(io.BytesIO(contents))
        width, height = img.size
    except Exception:
        raise HTTPException(status_code=400, detail="File is not a valid image.")

    _ensure_upload_dir()

    ext_map = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
    ext = ext_map.get(file.content_type, "png")
    stored_name = f"{uuid.uuid4().hex}.{ext}"

    db = get_database()
    async for session in db.get_session():
        # Delete existing floorplan for this floor_number if any
        result = await session.execute(
            select(AdvisorFloorplan).where(AdvisorFloorplan.floor_number == floor_number)
        )
        existing = result.scalar_one_or_none()
        if existing:
            old_path = UPLOAD_DIR / existing.stored_filename
            if old_path.exists():
                old_path.unlink()
            await session.execute(delete(AdvisorRecommendedPlacement).where(
                AdvisorRecommendedPlacement.floorplan_id == existing.id
            ))
            await session.execute(delete(AdvisorApPlacement).where(
                AdvisorApPlacement.floorplan_id == existing.id
            ))
            await session.delete(existing)
            await session.flush()

        # Save file to disk
        file_path = UPLOAD_DIR / stored_name
        file_path.write_bytes(contents)

        # Save metadata to DB
        floorplan = AdvisorFloorplan(
            floor_number=floor_number,
            floor_label=floor_label,
            square_feet=square_feet,
            filename=file.filename or "floorplan",
            stored_filename=stored_name,
            content_type=file.content_type,
            width=width,
            height=height,
            file_size=len(contents),
        )
        session.add(floorplan)
        await session.commit()
        await session.refresh(floorplan)

        return _fp_to_response(floorplan)


@router.get("/", response_model=list[FloorplanResponse])
async def get_floorplans():
    """Get all floor metadata, sorted by floor_number."""
    db = get_database()
    async for session in db.get_session():
        result = await session.execute(
            select(AdvisorFloorplan).order_by(AdvisorFloorplan.floor_number)
        )
        rows = result.scalars().all()
        return [_fp_to_response(fp) for fp in rows]


@router.get("/image")
async def get_floorplan_image(floor: int = Query(1)):
    """Serve the raw floorplan image file for a specific floor."""
    db = get_database()
    async for session in db.get_session():
        result = await session.execute(
            select(AdvisorFloorplan).where(AdvisorFloorplan.floor_number == floor)
        )
        fp = result.scalar_one_or_none()
        if not fp:
            raise HTTPException(status_code=404, detail=f"No floorplan for floor {floor}.")
        file_path = UPLOAD_DIR / fp.stored_filename
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="Floorplan file not found on disk.")
        return FileResponse(
            path=str(file_path),
            media_type=fp.content_type,
            filename=fp.filename,
        )


@router.delete("/")
async def delete_floorplan(floor: int = Query(...)):
    """Delete a single floor's floorplan and all associated placements/recommendations."""
    db = get_database()
    async for session in db.get_session():
        result = await session.execute(
            select(AdvisorFloorplan).where(AdvisorFloorplan.floor_number == floor)
        )
        fp = result.scalar_one_or_none()
        if not fp:
            raise HTTPException(status_code=404, detail=f"No floorplan for floor {floor}.")

        file_path = UPLOAD_DIR / fp.stored_filename
        if file_path.exists():
            file_path.unlink()

        await session.execute(delete(AdvisorRecommendedPlacement).where(
            AdvisorRecommendedPlacement.floorplan_id == fp.id
        ))
        await session.execute(delete(AdvisorApPlacement).where(
            AdvisorApPlacement.floorplan_id == fp.id
        ))
        await session.delete(fp)
        await session.commit()

        return {"detail": f"Floor {floor} deleted."}


# ------------------------------------------------------------------
# AP Placements
# ------------------------------------------------------------------


@router.post("/placements")
async def save_placements(data: ApPlacementBatchSave):
    """Batch save AP placements for a specific floor (replace-all strategy)."""
    db = get_database()
    async for session in db.get_session():
        result = await session.execute(
            select(AdvisorFloorplan).where(AdvisorFloorplan.floor_number == data.floor_number)
        )
        fp = result.scalar_one_or_none()
        if not fp:
            raise HTTPException(status_code=400, detail=f"No floorplan for floor {data.floor_number}.")

        # Delete existing placements for this floor
        await session.execute(delete(AdvisorApPlacement).where(
            AdvisorApPlacement.floorplan_id == fp.id
        ))

        for p in data.placements:
            placement = AdvisorApPlacement(
                floorplan_id=fp.id,
                ap_mac=p.ap_mac,
                x_percent=p.x_percent,
                y_percent=p.y_percent,
            )
            session.add(placement)

        await session.commit()
        return {"detail": f"Saved {len(data.placements)} placement(s) for floor {data.floor_number}."}


@router.get("/placements", response_model=list[ApPlacementResponse])
async def get_placements(floor: int = Query(1)):
    """Get AP placements for a specific floor."""
    db = get_database()
    async for session in db.get_session():
        result = await session.execute(
            select(AdvisorFloorplan).where(AdvisorFloorplan.floor_number == floor)
        )
        fp = result.scalar_one_or_none()
        if not fp:
            return []

        result = await session.execute(
            select(AdvisorApPlacement).where(AdvisorApPlacement.floorplan_id == fp.id)
        )
        rows = result.scalars().all()
        return [
            ApPlacementResponse(
                id=r.id,
                floorplan_id=r.floorplan_id,
                ap_mac=r.ap_mac,
                x_percent=r.x_percent,
                y_percent=r.y_percent,
            )
            for r in rows
        ]


# ------------------------------------------------------------------
# Recommendations
# ------------------------------------------------------------------


@router.post("/recommend", response_model=list[RecommendedPlacementResponse])
async def recommend_placements(data: RecommendationRequest):
    """Run local AP placement algorithm for a floor. Saves results to DB."""
    from tools.network_advisor.services.recommender import recommend_placements as run_algo

    db = get_database()
    async for session in db.get_session():
        # Get floorplan
        result = await session.execute(
            select(AdvisorFloorplan).where(AdvisorFloorplan.floor_number == data.floor_number)
        )
        fp = result.scalar_one_or_none()
        if not fp:
            raise HTTPException(status_code=400, detail=f"No floorplan for floor {data.floor_number}.")

        if not fp.square_feet:
            raise HTTPException(
                status_code=400,
                detail="Square footage is required for recommendations. Update the floor's square footage first.",
            )

        # Get environment profile for construction type
        profile_result = await session.execute(select(EnvironmentProfile).limit(1))
        profile = profile_result.scalar_one_or_none()
        construction_type = profile.construction_type if profile else "wood"

        # Get existing placements
        placement_result = await session.execute(
            select(AdvisorApPlacement).where(AdvisorApPlacement.floorplan_id == fp.id)
        )
        existing = [
            {"x_percent": p.x_percent, "y_percent": p.y_percent}
            for p in placement_result.scalars().all()
        ]

        # Run algorithm
        suggestions = run_algo(
            floor_sqft=fp.square_feet,
            construction_type=construction_type,
            existing_placements=existing,
            image_width=fp.width,
            image_height=fp.height,
        )

        # Clear old recommendations for this floor
        await session.execute(delete(AdvisorRecommendedPlacement).where(
            AdvisorRecommendedPlacement.floorplan_id == fp.id
        ))

        # Save new recommendations
        saved = []
        for s in suggestions:
            rec = AdvisorRecommendedPlacement(
                floorplan_id=fp.id,
                x_percent=s["x_percent"],
                y_percent=s["y_percent"],
                reason=s.get("reason"),
            )
            session.add(rec)
            await session.flush()
            saved.append(RecommendedPlacementResponse(
                id=rec.id,
                floorplan_id=rec.floorplan_id,
                x_percent=rec.x_percent,
                y_percent=rec.y_percent,
                reason=rec.reason,
            ))

        await session.commit()
        return saved


@router.post("/recommend/explain", response_model=RecommendExplainResponse)
async def explain_recommendations(data: RecommendationRequest):
    """Send algorithm output + context to LLM for natural-language explanation."""
    from tools.network_advisor.services.llm_client import explain_placement

    db = get_database()
    async for session in db.get_session():
        # Get floorplan
        result = await session.execute(
            select(AdvisorFloorplan).where(AdvisorFloorplan.floor_number == data.floor_number)
        )
        fp = result.scalar_one_or_none()
        if not fp:
            raise HTTPException(status_code=400, detail=f"No floorplan for floor {data.floor_number}.")

        # Get profile
        profile_result = await session.execute(select(EnvironmentProfile).limit(1))
        profile = profile_result.scalar_one_or_none()

        # Get existing placements
        placement_result = await session.execute(
            select(AdvisorApPlacement).where(AdvisorApPlacement.floorplan_id == fp.id)
        )
        existing_aps = [
            {"ap_mac": p.ap_mac, "x_percent": p.x_percent, "y_percent": p.y_percent}
            for p in placement_result.scalars().all()
        ]

        # Get recommendations
        rec_result = await session.execute(
            select(AdvisorRecommendedPlacement).where(
                AdvisorRecommendedPlacement.floorplan_id == fp.id
            )
        )
        recommendations = [
            {"x_percent": r.x_percent, "y_percent": r.y_percent, "reason": r.reason}
            for r in rec_result.scalars().all()
        ]

        floor_info = {
            "floor_number": fp.floor_number,
            "floor_label": fp.floor_label or f"Floor {fp.floor_number}",
            "square_feet": fp.square_feet,
            "construction_type": profile.construction_type if profile else "wood",
            "width": fp.width,
            "height": fp.height,
        }

        explanation = await explain_placement(
            floor_info=floor_info,
            existing_aps=existing_aps,
            recommendations=recommendations,
        )

        return RecommendExplainResponse(
            explanation=explanation,
            suggestions=recommendations,
        )


@router.get("/recommendations", response_model=list[RecommendedPlacementResponse])
async def get_recommendations(floor: int = Query(1)):
    """Get saved recommended placements for a floor."""
    db = get_database()
    async for session in db.get_session():
        result = await session.execute(
            select(AdvisorFloorplan).where(AdvisorFloorplan.floor_number == floor)
        )
        fp = result.scalar_one_or_none()
        if not fp:
            return []

        result = await session.execute(
            select(AdvisorRecommendedPlacement).where(
                AdvisorRecommendedPlacement.floorplan_id == fp.id
            )
        )
        rows = result.scalars().all()
        return [
            RecommendedPlacementResponse(
                id=r.id,
                floorplan_id=r.floorplan_id,
                x_percent=r.x_percent,
                y_percent=r.y_percent,
                reason=r.reason,
            )
            for r in rows
        ]


@router.delete("/recommendations")
async def delete_recommendations(floor: int = Query(...)):
    """Clear recommendations for a floor."""
    db = get_database()
    async for session in db.get_session():
        result = await session.execute(
            select(AdvisorFloorplan).where(AdvisorFloorplan.floor_number == floor)
        )
        fp = result.scalar_one_or_none()
        if not fp:
            raise HTTPException(status_code=404, detail=f"No floorplan for floor {floor}.")

        await session.execute(delete(AdvisorRecommendedPlacement).where(
            AdvisorRecommendedPlacement.floorplan_id == fp.id
        ))
        await session.commit()

        return {"detail": f"Recommendations cleared for floor {floor}."}
