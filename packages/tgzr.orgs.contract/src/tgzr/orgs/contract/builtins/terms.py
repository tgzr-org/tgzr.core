"""The ``terms`` builtin's contract (V3-D78): terms of use members agree to.

Terms are declared by name. The org ships built-in terms (``uploaded_images``);
org admins add more, edit them and retire them. Changing a text raises its
version, and an agreement counts for one version only. Modules require an
agreement in their commands (``AgreementRequired``: a refusal whose reason is
``agreement_required``); clients show the text and agree first::

    status = session.query(terms.status, {"name": "uploaded_images"})
    if not status.agreed:
        session.command(terms.agree, terms.Agree(name="uploaded_images", version=status.version))
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field
from tgzr.orgs.contract.refs import CommandRef, NoParams, QueryRef

__all__ = [
    "AGREEMENT_REQUIRED",
    "BUILTIN_TERMS",
    "NAME_PATTERN",
    "UPLOADED_IMAGES",
    "Agree",
    "CreateTerms",
    "EditTerms",
    "NameParams",
    "TermsRow",
    "TermsStatus",
    "agree",
    "create_terms",
    "edit_terms",
    "get",
    "list_terms",
    "retire_terms",
    "status",
]

NAME_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
AGREEMENT_REQUIRED = "agreement_required"  # the refusal reason (module API 2.3)
UPLOADED_IMAGES = "uploaded_images"

_UPLOADED_IMAGES_TEXT = """\
Before you upload an image to this organization, please read and accept the following.

1. **Your responsibility.** You are responsible for every image you upload. Only upload images
   you have the right to share with the members who can see where you post them: images you
   made, images your organization owns, or images you are allowed to use.
2. **What not to upload.** Do not upload images that are illegal or offensive, that infringe
   someone else's rights, or that reveal personal or confidential information without permission
   (for example screenshots of private messages, documents or passwords).
3. **What the organization keeps.** The organization stores your images and shows them to the
   members who may read the place where you posted them. It keeps them as long as its retention
   rules say, or until the message is deleted. Images are not encrypted for you alone, and
   deleting your account does not delete the images you posted.
4. **Removal.** Moderators and administrators may delete any image that breaks these rules or
   the organization's other rules.
5. **Changes.** If this text changes, you will be asked to accept the new version before your
   next upload.

By choosing **I agree**, you accept these terms.
"""

# name -> (title, text): version 1 of each built-in terms, until an admin edits it.
BUILTIN_TERMS: dict[str, tuple[str, str]] = {
    UPLOADED_IMAGES: ("Uploaded Images", _UPLOADED_IMAGES_TEXT),
}


class CreateTerms(BaseModel):
    name: str = Field(pattern=NAME_PATTERN, description="Unique and immutable, e.g. 'shared_files'")
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=50_000, description="Markdown")


class EditTerms(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=50_000, description="Markdown; a new text raises the version")


class NameParams(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)


class Agree(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    version: int = Field(ge=1, description="The version the member read; refused when it is not the current one")


class TermsRow(BaseModel):
    name: str
    title: str
    text: str
    version: int
    builtin: bool
    retired: bool
    updated_at: datetime | None  # None: a built-in text never edited


class TermsStatus(BaseModel):
    name: str
    version: int  # the current version
    agreed_version: int | None  # the caller's latest agreement, if any
    agreed: bool  # agreed to the current version (always True for retired terms)


create_terms = CommandRef[CreateTerms]("terms.Terms.create", creates=True)
edit_terms = CommandRef[EditTerms]("terms.Terms.edit", creates=True)
retire_terms = CommandRef[NameParams]("terms.Terms.retire", creates=True)
agree = CommandRef[Agree]("terms.Agreement.agree", creates=True)
list_terms = QueryRef[NoParams, list[TermsRow]]("terms.list")
get = QueryRef[NameParams, TermsRow]("terms.get")
status = QueryRef[NameParams, TermsStatus]("terms.status")
