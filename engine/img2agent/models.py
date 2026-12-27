"""Request and reply shapes of the API. The TypeScript types are generated from here (tools/generate_docs.py)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Input(BaseModel):
    """Request body: an unknown field is an error, not ignored."""

    model_config = ConfigDict(extra="forbid")


# --- Setting changes --------------------------------------------------------------------

class AddLora(Input):
    name: str
    strength: float | None = Field(None, description="Empty: by family (Anima 1.0, SDXL 0.85, style 0.8)")


class Overrides(Input):
    """Setting changes, applied to the record (PATCH) or to a single generation or column. An empty field stays as it is.

    LoRA target: its number in the chain ("1"), "character" (its own LoRA), "style", or part of the LoRA name."""

    model: str | None = None
    width: int | None = Field(None, ge=64, le=8192)
    height: int | None = Field(None, ge=64, le=8192)
    steps: int | None = Field(None, ge=1, le=1000)
    cfg: float | None = Field(None, ge=0, le=100)
    sampler: str | None = None
    scheduler: str | None = None
    clip_skip: int | None = None
    negative: str | None = None
    base_prompt: str | None = None
    lora_strength: dict[str, float] = Field(default_factory=dict)
    lora_change: dict[str, str] = Field(default_factory=dict)
    lora_add: list[AddLora] = Field(default_factory=list)
    lora_remove: list[str] = Field(default_factory=list)


class VariantChanges(Overrides):
    name: str | None = Field(None, description="Variant name (Base, Artstyle, 2…)")
    full_name: str | None = Field(None, description="Unique name; a prefix that was not customized follows it")
    prefix: str | None = Field(None, description="File name prefix; empty text returns it to the full name")


# --- Characters -------------------------------------------------------------------------

class LoraInfo(BaseModel):
    no: int
    name: str
    strength: float | None = None
    style: bool = False
    link: str = ""


class Problem(BaseModel):
    kind: Literal["lora", "model"]
    name: str
    no: int | None = None
    suggestion: str = Field("", description="The new path, if exactly one other file has the same name")
    candidate_count: int = 0


class Variant(BaseModel):
    id: str
    character_id: str
    name: str
    full_name: str
    family: Literal["anima", "sdxl"]
    base_prompt: str
    negative: str | None = None
    model: str | None = None
    width: int | None = None
    height: int | None = None
    steps: int | None = None
    cfg: float | None = None
    sampler: str | None = None
    scheduler: str | None = None
    clip_skip: int | None = None
    prefix: str = ""
    loras: list[LoraInfo] = []
    warnings: list[str] = []
    problems: list[Problem] = []
    image_count: int = 0
    last_generation: float | None = None
    updated: str = ""
    seconds: float | None = Field(None, description="Estimated seconds per image; only when a single character is read")


class Character(BaseModel):
    id: str
    name: str
    series: str = ""
    favorite: bool = False
    note_: str = Field("", alias="note", serialization_alias="note")
    llm_note: str = Field("", description="Note the agent reads when it works with this character")
    default: str
    variants: list[Variant]
    image_count: int = 0
    last_generation: float | None = None
    model_config = ConfigDict(populate_by_name=True)


class CharacterChanges(Input):
    name: str | None = None
    series: str | None = Field(None, description="Empty text: detect from the LoRA folder")
    favorite: bool | None = None
    note_: str | None = Field(None, alias="note")
    llm_note: str | None = None
    default: str | None = None


class AddCharacter(Input):
    """Adds by hand or from a LoRA. With lora: the family template + the LoRA + the 2nd line of its note."""

    name: str
    character_id: str = Field("", description="If given, added to this character as a new variant")
    variant_name: str = ""
    lora: str = ""
    lora_strength: float | None = None
    style_lora: str = ""
    family: Literal["anima", "sdxl"] | None = Field(None, description="Empty: detected from the LoRA file")
    identity: str | None = Field(None, description="Trigger + identity appended to the base; None: from the LoRA note")
    settings: Overrides | None = Field(None, description="Settings written over the template")
    prefix: str = ""
    dry_run: bool = False


class AddPng(Input):
    """Adds from a PNG that was uploaded with POST /upload or is in the output folder."""

    image: str
    name: str
    character_id: str = ""
    variant_name: str = ""
    base_prompt: str | None = None
    prompt_field: str = Field("", description="<node>.<field>; empty: automatic")
    prefix: str = ""


class AddVariant(Input):
    """Copy of an existing variant, with optional changes."""

    source: str
    name: str = Field("", description="Name of the new variant")
    full_name: str = ""
    changes: Overrides | None = None
    separate_character: bool = False


class Merge(Input):
    target: str
    characters: list[str]


class Split(Input):
    variants: list[str]
    name: str = ""


class SelectVersions(Input):
    variants: list[str]


class TextOperation(Input):
    operation: Literal["add", "find", "change"]
    text: str = ""
    find: str = ""
    replacement: str = ""


class LoraOperation(Input):
    operation: Literal["strength", "add", "remove", "change"]
    name: str = Field(description='LoRA name, or "character" / "style"')
    strength: float | None = None
    new: str = ""


class BulkRequest(Input):
    variants: list[str]
    dry_run: bool = True
    model: str = ""
    width: int | None = None
    height: int | None = None
    steps: int | None = None
    cfg: float | None = None
    sampler: str = ""
    scheduler: str = ""
    base: TextOperation | None = None
    negative: TextOperation | None = None
    lora: LoraOperation | None = None


class Diff(BaseModel):
    field: str
    old: str
    new: str
    variant: str = ""


class BulkRow(BaseModel):
    id: str
    name: str
    diffs: list[Diff]


class BulkResult(BaseModel):
    selected: int
    changing: list[BulkRow]
    same: int
    errors: list[dict[str, str]]
    applied: bool = False
    history: int = Field(0, description="History record: POST /history/{record}/undo reverts only this")


class HistoryCharacter(BaseModel):
    id: str
    name: str
    before_exists: bool
    after_exists: bool
    diffs: list[Diff] = []


class HistoryRecord(BaseModel):
    id: int
    time: float
    source: str
    kind: str
    summary: str
    undone: bool
    characters: list[HistoryCharacter]


class Restore(Input):
    side: Literal["before", "after"] = "before"
    characters: list[str] = []


# --- Generation ------------------------------------------------------------------------

class GenerationRequest(Input):
    characters: list[str] = Field(default_factory=list, description="Ids or names; separate images for each, same seeds")
    prompt: str = ""
    rows: bool = Field(False, description="Each line of prompt is a separate prompt ('#seed:', '#require:', '||| seed')")
    prompts: list[str] = Field(default_factory=list, description="Ready list of prompts (instead of prompt)")
    count: int = Field(1, ge=1, le=5000, description="Images per prompt and character")
    seed: int | None = Field(None, ge=0, le=2**32 - 1)
    use_base: bool = True
    negative_add: str = ""
    required: list[str] = []
    overrides: Overrides | None = None
    img2img: str = Field("", description="Image: uploaded name, output name or full path")
    denoise: list[float] = []
    dry_run: bool = False
    approved: bool = Field(False, description="Agent: the user explicitly asked for this number")
    ask_approval: bool = Field(False, description="Agent: the job waits until it is approved in the app")
    source: str = Field("", description="An image the user liked: character, scene, seed and size come from it; fields given here take priority")
    add: str = Field("", description="With source: tags to add to the scene")
    remove: list[str] = Field(default_factory=list, description="With source: tags to remove from the scene")
    short_seed: bool = Field(False, description="Seeds that are not given become short and consecutive (keeps agent output short)")
    wait: bool = Field(False, description="The reply comes when the job is finished")
    contact: int = Field(0, ge=0, le=768, description="With wait: one contact sheet with this cell size")


class VariationRequest(Input):
    image: str
    count: int = Field(4, ge=1, le=8)
    similarity: Literal["very-similar", "similar", "free"] = "similar"
    approved: bool = False
    wait: bool = False


class UpscaleRequest(Input):
    images: list[str]
    method: Literal["esrgan", "hires", "face"] = "esrgan"
    factor: float | None = Field(None, description="1.5, 2, 4; empty with hires = depends on the model")
    strength: float = Field(0.4, ge=0.05, le=1)
    approved: bool = False
    wait: bool = False


class PlanRow(BaseModel):
    no: int
    character: str
    prompt: str
    final_prompt: str
    seed: int | None = Field(None, description="Empty: picked at random when generating")
    label: str = ""
    dropped: list[str] = []
    missing: list[str] = []


class PlanSummary(BaseModel):
    total: int
    estimated_seconds: float
    rows: list[PlanRow]
    notes: list[str] = []
    negatives: list[str] = []
    chains: list[dict[str, Any]] = []
    needs_approval: bool = False
    approval_limit: int = 0


JobStatus = Literal["awaiting_approval", "queued", "paused", "running", "finished", "stopped"]


class JobSummary(BaseModel):
    id: str
    kind: Literal["generation", "variation", "upscale", "grid", "epoch"]
    title: str
    source: str = Field(description='"user" or "llm:<name>"')
    status: JobStatus
    held: bool = Field(False, description="Waits until the epoch test is finished")
    created: float
    started: float | None = None
    finished: float | None = None
    total: int
    completed: int
    failed: int
    missing: int = Field(description="Number of images that can still be completed")
    seconds_left: float | None = None
    message: str = ""
    grid: str = ""
    first_prompt: str = ""
    first_image: str = ""


class JobItem(BaseModel):
    no: int
    status: Literal["waiting", "running", "finished", "error"]
    variant_id: str = ""
    character: str = ""
    prompt: str = ""
    final_prompt: str = ""
    seed: int | None = None
    label: str = ""
    cell: list[str] | None = None
    width: int | None = None
    height: int | None = None
    image: str = Field("", description="Name for GET /image/{image}; empty: not ready yet")
    input: str = Field("", description="Upscale/img2img source; GET /input/{input}")
    duration: float | None = None
    cache: bool = False
    error: str = ""


class JobDetail(JobSummary):
    items: list[JobItem]
    contact: list[str] = []


class QueueStatus(BaseModel):
    running: JobSummary | None = None
    queued: list[JobSummary] = []
    paused: int = 0
    locked: bool = Field(False, description="An epoch test holds the queue")


class Reorder(Input):
    ids: list[str] = Field(description="New order of the queued jobs (the ones left out go last)")


class Stop(Input):
    now: bool = False


# --- Grid (Lab) --------------------------------------------------------------------------

class Column(Input):
    """variant: saved variant (+ overrides); lora: template + LoRA file (+ overrides); epoch: column of an epoch test."""

    kind: Literal["variant", "lora", "epoch"] = "variant"
    variant_id: str = ""
    file: str = Field("", description="lora/epoch: path relative to the LoRA folder")
    strength: float | None = None
    overrides: Overrides | None = None
    identity: str | None = Field(None, description="lora: identity appended to the base; None = from the LoRA note")
    label: str = Field("", description="Empty: automatic")


class Row(Input):
    name: str = ""
    prompt: str = ""
    seed: int = Field(1000, ge=0, le=2**32 - 1)
    size: list[int] | None = Field(None, description="[width, height]; None: the column's own size")
    frame: str = Field("", description="Dataset frame (Original column)")
    dataset: str = ""
    set: Literal["", "fidelity", "flexibility", "overfit"] = ""


SweepSetting = Literal["lora", "cfg", "steps", "model", "sampler", "scheduler", "resolution"]


class Sweep(Input):
    """Setting sweep: one column per value for each variant (or LoRA file)."""

    column: Column
    extra_columns: list[Column] = Field(default_factory=list, description="Other characters swept with the same values")
    setting: SweepSetting
    target: str = Field("", description="lora: which LoRA (name); empty: the character's own LoRA")
    values: list[str] = Field(default_factory=list, description='Text: "0.85", "euler", "832x1216"')


class CellRequest(Input):
    column: str
    row: str


class GenerateGrid(Input):
    cells: list[CellRequest] | None = Field(None, description="None: all missing, old and faulty cells")
    refresh: bool = Field(False, description="Generate the given cells again even if they are ready")
    dry_run: bool = False
    approved: bool = False


class ColumnInfo(BaseModel):
    key: str
    label: str
    detail: str = ""
    family: str = ""
    reference: bool = False
    status: Literal["candidate", "finalist", "eliminated"] = "candidate"
    note_: str = Field("", alias="note", serialization_alias="note")
    loras: list[LoraInfo] = []
    width: int | None = None
    height: int | None = None
    error: str = Field("", description="Why the column cannot be generated (missing file…)")
    definition: dict[str, Any] = {}
    epoch: int | None = None
    file: str = ""
    strength: float | None = None
    training: str = ""
    model_config = ConfigDict(populate_by_name=True)


class RowInfo(BaseModel):
    key: str
    name: str
    prompt: str
    seed: int
    width: int | None = None
    height: int | None = None
    frame: str = ""
    dataset: str = ""
    set: str = ""


class Cell(BaseModel):
    column: str
    row: str
    image: str
    status: Literal["clean", "old", "faulty"]
    reasons: list[str] = Field([], description="Why the cell is old or faulty, as readable text")
    lora: Literal["verified", "problem", "unverified", "none"]
    lora_message: str = ""
    seed: int | None = None
    digest: str = ""
    time: float = 0


class GridCounts(BaseModel):
    """Eliminated columns are not counted and not generated."""

    total: int
    ready: int
    missing: int
    old: int
    faulty: int
    unverified: int
    estimated_seconds: float


class Grid(BaseModel):
    id: str
    name: str
    columns: list[ColumnInfo]
    rows: list[RowInfo]
    cells: list[Cell]
    counts: GridCounts
    diffs: list[str] = Field([], description="Settings other than the LoRA that differ between columns; empty: all the same")
    jobs: list[str] = Field([], description="Unfinished jobs that generate this grid")
    updated: float = 0
    kind: Literal["character", "setting", "epoch"] = "character"
    definition: SaveGrid | None = Field(None, description="Saved definition (none for an epoch test)")


GridKind = Literal["character", "setting"]


class SaveGrid(Input):
    """Columns: columns or sweep. Rows: the marked test prompts (in list order), then rows."""

    name: str = ""
    kind: GridKind = Field("character", description="Only used for a new grid")
    columns: list[Column] = Field(default_factory=list)
    sweep: Sweep | None = None
    test_prompts: list[int] = Field(default_factory=list)
    rows: list[Row] = Field(default_factory=list)


class ColumnMark(Input):
    status: Literal["candidate", "finalist", "eliminated"] | None = None
    note_: str | None = Field(None, alias="note")


class ApplyColumn(Input):
    """Writes the column's settings to the character, or saves them as a new record."""

    key: str
    new: bool = False
    name: str = Field("", description="Name of the new variant or character")
    separate_character: bool = False
    strength: float | None = Field(None, description="lora/epoch column: LoRA strength to save")


class GridImage(Input):
    columns: list[str] | None = None
    rows: list[str] | None = None
    convert: bool = False
    original: bool = True


# --- Epoch test ---------------------------------------------------------------------------

class EpochFile(BaseModel):
    key: str = Field(description="Training + epoch (+ content); stays the same when the folder is renamed")
    file: str = Field(description="Current path; the last known one if the file is gone")
    epoch: int | None = None
    step: int | None = None
    size_mb: float = 0
    time: float = 0
    new: bool = False
    gone: bool = Field(False, description="It has images, but the file is no longer in the folder")


class TrainingInfo(BaseModel):
    dim: int | None = None
    alpha: str | None = None
    lr: str | None = None
    optimizer: str = ""
    image: int | None = None
    total_epoch: int | None = None
    steps: int | None = None
    resolution: str = ""
    model: str = ""
    finished: float | None = None
    labels: list[tuple[str, int]] = []


class Training(BaseModel):
    id: str
    name: str
    family: Literal["anima", "sdxl"]
    trigger: str
    epochs: list[EpochFile]
    info: TrainingInfo
    new: int = Field(0, description="Number of epochs not seen before")
    project_exists: bool = False
    in_folder: bool = True
    winner: str = ""


class Trainings(BaseModel):
    folder: str
    folder_exists: bool
    trainings: list[Training]


class OwnPrompt(Input):
    name: str = ""
    prompt: str


class Reference(Input):
    kind: Literal["variant", "lora", "winner"]
    value: str = Field(description="Variant id, LoRA path or, for winner, the release name")
    strength: float | None = None


class SecondTraining(Input):
    id: str
    epochs: list[str] = Field(default_factory=list, description="Epoch keys; empty: the last three epochs")
    base: str | None = Field(None, description="Empty: the main base with its own trigger")


class EpochSetup(Input):
    """PATCH: only the fields sent are changed. All of them are remembered."""

    base: str | None = None
    trigger: str | None = None
    epochs: list[str] | None = Field(None, description="Keys of the selected epochs")
    strengths: list[float] | None = None
    fidelity: bool | None = None
    flexibility: bool | None = None
    overfit: bool | None = None
    dataset: str | None = Field(None, description="Folder relative to the dataset folder")
    frames: list[str] | None = None
    test_prompts: list[int] | None = None
    prompts: list[OwnPrompt] | None = None
    seed_count: int | None = Field(None, ge=1, le=4)
    quality: Literal["draft", "quality"] | None = None
    size: list[int] | None = None
    references: list[Reference] | None = None
    extras: list[SecondTraining] | None = None
    lock: bool | None = Field(None, description="No other job starts until the test is finished")
    final: bool | None = Field(None, description="Final round: only the finalists, with extra seeds")
    final_seed: int | None = Field(None, ge=1, le=4)
    step: int | None = Field(None, ge=1, le=4, description="Last step shown in the window")
    new_seed: bool = False


class DatasetFrame(BaseModel):
    name: str
    caption: str
    size: list[int]
    source: list[int]


class SetScore(BaseModel):
    score: float = 0
    shows: int = 0


class ColumnScore(BaseModel):
    key: str
    total: SetScore
    fidelity: SetScore
    flexibility: SetScore
    overfit: SetScore


class Scores(BaseModel):
    row: int = Field(0, description="Choices that count")
    invalid: int = Field(0, description="Choices that do not count: the cell changed later, or they are from an old setup")
    old_setup: bool = Field(False, description="No choices with the current setup; the scores are from the previous one")
    columns: list[ColumnScore] = []


class Candidate(BaseModel):
    id: str
    name: str
    detail: str = ""


class EpochProject(BaseModel):
    id: str
    name: str
    family: Literal["anima", "sdxl"]
    trigger: str
    base: str
    in_folder: bool
    info: TrainingInfo
    epoch_list: list[EpochFile]
    epochs: list[str]
    strengths: list[float]
    fidelity: bool
    flexibility: bool
    overfit: bool
    dataset: str
    dataset_frames: list[DatasetFrame]
    frames: list[str]
    test_prompts: list[int]
    prompts: list[OwnPrompt]
    seeds: list[int]
    seed_count: int
    quality: Literal["draft", "quality"]
    size: list[int]
    references: list[Reference]
    extras: list[SecondTraining]
    sibling_trainings: list[Candidate] = Field([], description="Candidates for the second training; same character first")
    previous_winners: list[Candidate] = Field([], description="From the release folder; same character first")
    lock: bool
    final: bool
    final_seed: int
    step: int
    same_setup: bool = Field(description="The setup matches the last test, apart from the selected epochs")
    winner: str
    winner_strength: float | None = None
    release_warnings: list[str] = Field([], description="Reasons to confirm before releasing the winner; empty for a clean test")
    release_block: str = Field("", description="Why the winner cannot be released as it is")
    release: str = Field("", description="Name of the release folder; empty: not prepared yet")
    release_lora: str = Field("", description="Named copy of the winner in the LoRA folder; empty: not copied")
    suggested_name: str = Field("", description="Name of the last release with this training's character in it; empty: no release yet")
    character: str = ""
    grid: Grid
    scores: Scores
    blind: str = Field("", description="Unfinished blind comparison")
    blind_completed: int = 0
    blind_total: int = 0


class SelectWinner(Input):
    key: str = Field(description="Column key; empty text clears the choice")
    strength: float | None = Field(None, description="Recommended strength")


class StartBlind(Input):
    columns: list[str] | None = None
    finalists_only: bool = False


class BlindRow(BaseModel):
    no: int
    name: str
    prompt: str
    seed: int
    set: str
    frame: str = ""
    dataset: str = ""
    options: int
    selection: int | None = Field(None, description="Index from 0; -1 = tie")


class BlindSession(BaseModel):
    """No field shows epoch names until the session ends. Image: /epoch/{project}/blind/{id}/{no}/{index}"""

    id: str
    project: str
    rows: list[BlindRow]
    next: int | None = None
    finished: bool = False
    left_out: int = Field(0, description="Cells left out because they are missing, old or faulty")
    result: Scores | None = None


class BlindSelection(Input):
    no: int
    selection: int | None = Field(description="Index from 0, -1 for a tie, None takes the choice back")


# --- Release -------------------------------------------------------------------------------

class ReleaseRequest(Input):
    project: str
    name: str = Field(description="Folder and file name")
    folder: str | None = Field(None, description="Folder inside the LoRA folder for the copy, created if missing. None: no copy")
    strength: float | None = None
    overwrite: bool = Field(False, description="The old file is kept next to it with the .old suffix")
    approved: bool = Field(False, description="The warnings (release_warnings) were seen; otherwise 409 release_warning")


class AddShowcase(Input):
    images: list[str]


class Release(BaseModel):
    name: str
    folder: str
    file: str
    info: dict[str, Any]
    released: bool = Field(True, description="False: a winner is selected but the release is not prepared")
    updated: str = Field("", description="Character whose LoRA was switched to the new copy")


class ReleaseSummary(BaseModel):
    name: str
    released: bool
    epoch: int | None = None
    showcase: int = 0


# --- Agent area ------------------------------------------------------------------------------

class GuideTopic(BaseModel):
    name: str
    description: str
    size: int
    app: bool = Field(description="Has a part that ships with the app")
    personal: bool = Field(description="Has a part in the user's notes folder")


class Guide(BaseModel):
    main: str
    topics: list[GuideTopic]


class WriteNote(Input):
    """Adds a short entry to a topic file or to a character's agent note; with replacement, that line is replaced."""

    target: str = Field(description="Topic name or character")
    text: str = Field(min_length=1, max_length=2000)
    replacement: str = Field("", description="Text found in exactly one line; that line is replaced")
    section: str = Field("", description="Heading in the topic file; added at the end if missing")


class NoteResult(BaseModel):
    target: str
    kind: Literal["topic", "character"]
    previous: str = Field("", description="The replaced line")
    size: int
    warning: str = ""


class LlmLink(BaseModel):
    folder: str
    command: str
    mcp: str = Field(description="JSON to paste into an MCP client")


class TestRequest(Input):
    """Comparison grid built by the agent; also shown in the Lab."""

    characters: list[str] = []
    loras: list[AddLora] = Field([], description="LoRAs without a character, on the family template")
    prompts: list[str] = Field([], description="May contain '||| seed'")
    saved: bool = Field(False, description="The user's test prompts; their text and images are not returned to the agent")
    sweep: str = Field("", description="setting=value,value (cfg, steps, model, sampler, scheduler, resolution, lora or lora:<name>)")
    extra_loras: list[AddLora] = Field([], description="Each one is a separate column per character")
    bare: bool = Field(False, description="With extra_loras: add a column without them")
    size: list[int] | None = None
    name: str = ""
    dry_run: bool = False
    approved: bool = False


# --- Outputs ---------------------------------------------------------------------------------

class Output(BaseModel):
    image: str
    time: float
    favorite: bool
    upscale: bool
    width: int | None = None
    height: int | None = None
    seed: int | None = None
    prompt: str = ""
    character_id: str = ""
    variant_id: str = ""
    size: int = 0


class Outputs(BaseModel):
    total: int
    items: list[Output]
    scanning: bool = False


class GalleryPage(BaseModel):
    total: int | None = Field(None, description="Only on the first page")
    items: list[Output]
    cursor: str = Field("", description="For the next page; empty: no more")


class GalleryCount(BaseModel):
    name: str
    count: int


class GalleryFilters(BaseModel):
    folders: list[GalleryCount] = Field(description='"." is the main folder; the others include their subfolders')
    months: list[GalleryCount] = Field(description="YYYY-MM, newest first")
    unread: int = Field(0, description="Images whose prompt has not been read yet")
    scanning: bool = False


class ImageInfo(Output):
    extra: str = Field("", description="The part of the prompt outside the base")
    path: str = ""
    source: str = Field("", description="If upscaled, the image it was made from; prompt and seed are from that one")
    family: str = ""
    model: str = ""
    steps: int | None = None
    cfg: float | None = None
    sampler: str = ""
    scheduler: str = ""


class PromptDraft(BaseModel):
    prompt: str
    full_prompt: str = ""
    seed: int | None = None
    size: list[int] | None = None
    family: str = ""
    characters: list[str] = []
    variants: list[str] = []


class SelectImage(Input):
    image: str


class ShowFolder(Input):
    place: Literal["image", "output", "lora", "training", "trial", "dataset", "grid", "release", "data"]
    name: str = Field("", description="image: image name (opened selected); release: release name")


class ImageList(Input):
    images: list[str]
    cell: int = Field(320, ge=96, le=768)


# --- Prompts, templates, LoRA -------------------------------------------------------------------

class TestPrompt(Input):
    id: int = 0
    name: str = ""
    prompt: str
    seed: int | None = None
    family: Literal["anima", "sdxl"] = "anima"
    size: list[int] | None = None


class TestPrompts(Input):
    prompts: list[TestPrompt]


class Template(BaseModel):
    family: Literal["anima", "sdxl"]
    source: str = ""
    previous_exists: bool = False
    setting: Variant


class TemplateChanges(Input):
    changes: Overrides | None = None
    source_variant: str = Field("", description="Use this variant's settings (without LoRAs and base) as the template")
    revert: bool = False


class LoraRecord(BaseModel):
    name: str
    family: str = ""
    style: bool = False
    used_by: list[str] = []


class LoraList(BaseModel):
    loras: list[LoraRecord]
    folders: list[tuple[str, int]]
    comfy_open: bool


class LoraDetail(BaseModel):
    name: str
    family: str
    family_source: str
    note_: str = Field("", alias="note", serialization_alias="note")
    identity: str = ""
    link: str = ""
    used_by: list[str] = []
    model_config = ConfigDict(populate_by_name=True)


class TagList(Input):
    tags: list[str] = Field(max_length=5000)


class TagProblem(BaseModel):
    tag: str
    original: str = Field(description="The real tag if this is an alias; empty: not in the list")
    suggestion: list[str] = []


class TagSuggestion(BaseModel):
    tag: str
    kind: str
    count: int
    alias: str = ""


# --- Status --------------------------------------------------------------------------------------

class ComfyStatus(BaseModel):
    status: Literal["open", "closed", "starting", "unknown"]
    message: str = ""
    address: str = ""
    gpu: str = ""


class ComfyTest(BaseModel):
    open: bool
    ms: int = 0
    message: str = ""


class Restart(Input):
    force: bool = Field(False, description="Even if it interrupts a running job")


class UseModels(Input):
    ids: list[str] = Field(default_factory=list, description="Items of GET /setup; empty: all that are offered")


class SetupAction(BaseModel):
    """What fixes the item. start: open ComfyUI; choose_program: the file that starts ComfyUI is not known; address: the typed
    address; folder: choose the folder in the settings; use_model: the file in value can go into the template; link: page to
    download from."""

    kind: Literal["start", "choose_program", "address", "folder", "use_model", "link"]
    value: str = ""


class SetupItem(BaseModel):
    id: Literal["comfy", "output_folder", "lora_folder", "anima_model", "anima_text_encoder", "anima_vae", "sdxl_model", "upscale", "face"]
    state: Literal["ok", "missing", "optional", "unknown"] = Field(description="unknown: ComfyUI has to run first")
    title: str
    detail: str = ""
    action: SetupAction | None = None


class Setup(BaseModel):
    connected: bool = Field(description="ComfyUI answers and its output folder is known")
    models: bool = Field(description="One model family has all its files")
    items: list[SetupItem]


class FolderStatus(BaseModel):
    field: str = Field(description="Field name in Settings")
    path: str = Field("", description="Full path in use; empty: unknown")
    exists: bool = False
    automatic: bool = Field(False, description="Not chosen by hand, detected")


class Status(BaseModel):
    version: str
    root: str
    windowed: bool
    comfy: ComfyStatus
    queue: QueueStatus
    character: int
    variant_count: int
    output_folder: str
    lora_folder: str
    approval_limit: int
    client: Literal["app", "llm"]
    undo: str | None = None
    redo: str | None = None
    news: str = Field("", description="Work completed at this start (backup restored)")
    warnings: list[str] = Field([], description="Files repaired, or not repairable, at start (window only)")


class Options(BaseModel):
    models: dict[str, list[str]] = Field(description="anima / sdxl")
    samplers: list[str]
    schedulers: list[str]
    current: bool = Field(description="False: ComfyUI is closed, this is the last known list")


class BackupRecord(BaseModel):
    name: str
    time: float
    size: int


class BackupStatus(BaseModel):
    backups: list[BackupRecord]
    git_url: str
    git_last: float | None = None
    git_message: str = ""
    git_pending: bool = Field(False, description="The latest changes are not pushed yet; it is retried automatically")


class GitUrl(Input):
    address: str


class ErrorReply(BaseModel):
    """Every error has this shape (HTTP 4xx/5xx)."""

    error: str
    hint: str = ""
    code: str = "error"


class Ok(BaseModel):
    ok: bool = True
    message: str = ""
    id: str = ""


# --- Results, uploads, small replies ----------------------------------------------------------------

class GeneratedImage(BaseModel):
    no: int
    character: str = ""
    image: str
    path: str = ""
    seed: int | None = None
    label: str = ""
    size: list[int] | None = Field(None, description="Upscale: size of the output")
    input_size: list[int] | None = Field(None, description="Upscale: size of the source")


class GenerationResult(BaseModel):
    """Reply of the endpoints that start a generation. dry_run: only the plan; wait: the images when finished; otherwise job."""

    plan: PlanSummary | None = None
    job: JobSummary | None = Field(None, serialization_alias="job", validation_alias="job")
    images: list[GeneratedImage] = []
    hidden: bool = Field(False, description="The images are not available to the agent; the user sees them in the Lab")
    errors: list[str] = []
    contact: list[str] = Field([], description="Paths of the contact sheet files")
    model_config = ConfigDict(populate_by_name=True)


class Uploaded(BaseModel):
    image: str = Field(description="Name to use as 'image' in the other endpoints")
    name: str
    width: int
    height: int


class PngSummary(BaseModel):
    prompt_field: str
    prompt: str
    fields: list[dict[str, str]]
    family: str
    settings: dict[str, Any]


class UpscaleInfo(BaseModel):
    input: str
    name: str
    width: int
    height: int
    redrawable: bool
    reason: str
    family: str
    auto_factor: float


class Repair(BaseModel):
    fixed: list[str]
    left: list[str]
    history: int = 0


class UndoResult(BaseModel):
    history: int
    summary: str
    characters: list[str]


class NewRecord(BaseModel):
    character: Character
    variant_id: str
    dry_run: bool = False
    history: int = 0


class CharacterResult(BaseModel):
    """Merge and split: the resulting character and the history record."""

    character: Character
    history: int


class BrokenRecord(BaseModel):
    """A character whose file cannot be read; not listed and not usable for generation."""

    id: str
    name: str
    reason: str
    recoverable: bool = Field(description="Its history has a state to return to")


class GridRecord(BaseModel):
    id: str
    name: str
    kind: GridKind = "character"
    updated: float
    cell: int


class DatasetFolder(BaseModel):
    path: str
    count: int


class AppliedColumn(BaseModel):
    character_id: str
    variant_id: str
    history: int = 0


class ContactResult(BaseModel):
    contact: list[str]


class PathResult(BaseModel):
    path: str


#: Event name -> (TypeScript type, description). Sent over /events as {kind, data}.
EVENTS: dict[str, tuple[str, str]] = {
    "hello": ("{ version: string }", "Connected; read the state with GET /status."),
    "comfy": ("ComfyStatus", "ComfyUI opened, closed or is starting."),
    "job": ("JobSummary", "Status or counts of the job changed (also sent after every image)."),
    "item": ("{ job_id: string; no: number; status: 'running' | 'finished' | 'error'; image?: string; seed?: number | null; "
            "duration?: number; error?: string; estimated_seconds?: number; cell?: [string, string] | null }", "One image started, finished or failed."),
    "progress": ("{ job_id: string; no: number; value: number; max: number; node: string }",
                 "Step progress, at most 4 per second. node: KSampler, ImageUpscaleWithModel, FaceDetailer…"),
    "queue": ("Record<string, never>", "The queue changed or is empty; GET /queue."),
    "characters": ("{ ids: string[]; history: number }", "These characters changed (empty list: all). GET returns 404 for a deleted one."),
    "templates": ("{ family: 'anima' | 'sdxl' }", "A template changed."),
    "test_prompts": ("Record<string, never>", "The test prompts changed."),
    "grid": ("{ id: string }", "Definition, mark or note of the grid changed."),
    "epoch": ("{ id: string }", "The epoch project changed."),
    "release": ("{ name: string }", "A release was prepared or its showcase changed."),
    "outputs": ("Record<string, never>", "The output index was refreshed (counts, latest generations)."),
    "favorite": ("{ old: string; image: string; favorite: boolean }", "The image name (favorite) changed."),
    "settings": ("Record<string, never>", "Settings changed."),
}


class Event(BaseModel):
    """WebSocket text message. A binary message = live preview: 4 bytes of header length (big-endian) + JSON
    {job_id, no, kind} + the image."""

    kind: str
    data: dict[str, Any]
