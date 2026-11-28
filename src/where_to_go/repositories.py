from __future__ import annotations

from collections.abc import Iterable
from itertools import groupby
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, or_
from sqlmodel import col, select

from where_to_go.db import Database
from where_to_go.models import (
    InstagramProfile,
    InstagramReading,
    InstagramUrls,
    City,
    CityContents,
    CollectedPost,
    Collection,
    CollectionPublic,
    DevNote,
    Event,
    EventFacts,
    ExtractedEvent,
    ExtractedPlace,
    ForeignPost,
    Mark,
    Mention,
    PhotoText,
    ChannelLink,
    Place,
    Post,
    PotentialSource,
    PotentialSourcePost,
    Setting,
    Source,
    SourceKind,
    HiddenTags,
    Tag,
    TagVisibility,
    PageFacts,
    TelegramPostLink,
    TelegramUrls,
    WebPage,
    WebSite,
)
from where_to_go.settings import AppSettings


def _now() -> datetime:
    return datetime.now(UTC)


class SettingsRepository:
    """Stores AppSettings field by field, so a new setting needs no storage code."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def load(self) -> AppSettings:
        with self._db.session() as s:
            return AppSettings.model_validate({row.key: row.value for row in s.exec(select(Setting))})

    def update(self, **change: Any) -> AppSettings:
        updated = AppSettings.model_validate({**self.load().model_dump(), **change})
        with self._db.session() as s:
            for key in change:
                s.merge(Setting(key=key, value=updated.model_dump(mode="json")[key]))
            s.commit()
        return updated


class CityRepository:
    def __init__(self, db: Database, settings: SettingsRepository) -> None:
        self._db = db
        self._settings = settings

    def add(self, city: City) -> City:
        """The first city a user adds becomes the active one."""
        city = self._save(city)
        if self._settings.load().active_city_id is None:
            self._settings.update(active_city_id=city.id)
        return city

    def change(self, city_id: int, **fields: Any) -> City:
        with self._db.session() as s:
            city = s.get(City, city_id)
            if city is None:
                raise KeyError(city_id)
            city.sqlmodel_update(fields)
            s.add(city)
            s.commit()
            s.refresh(city)
            return city

    def named(self, name: str) -> City | None:
        """Case does not matter, in any alphabet: SQLite lowers Latin letters only."""
        return next((city for city in self.all() if city.name.casefold() == name.strip().casefold()), None)

    def contents(self, city_id: int) -> CityContents:
        with self._db.session() as s:
            sources = s.exec(select(func.count()).select_from(Source).where(Source.city_id == city_id)).one()
            events = list(s.exec(select(Event).where(Event.city_id == city_id)))
        marked = sum(1 for e in events if e.interest is not None or e.plan is not None)
        return CityContents(sources=sources, events=len(events), marked_events=marked)

    def delete(self, city_id: int) -> None:
        """Everything of the city goes with it, in one transaction: its sources with their posts, its cards, places
        and leads. A city that was active hands the feed over to another one, if there is any."""
        with self._db.session() as s:
            for model in (PotentialSource, Place, Event, Source):
                for row in s.exec(select(model).where(model.city_id == city_id)).unique():
                    s.delete(row)
                s.flush()
            city = s.get(City, city_id)
            if city is not None:
                s.delete(city)
            s.commit()
        if self._settings.load().active_city_id == city_id:
            rest = self.all()
            self._settings.update(active_city_id=rest[0].id if rest else None)

    def get(self, city_id: int) -> City | None:
        with self._db.session() as s:
            return s.get(City, city_id)

    def active(self) -> City | None:
        city_id = self._settings.load().active_city_id
        return self.get(city_id) if city_id else None

    def all(self) -> list[City]:
        with self._db.session() as s:
            return list(s.exec(select(City).order_by(City.name)))

    def _save(self, city: City) -> City:
        with self._db.session() as s:
            s.add(city)
            s.commit()
            s.refresh(city)
            return city


class SourceRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, source: Source) -> Source:
        """A new source goes last in its city."""
        with self._db.session() as s:
            last = s.exec(select(func.max(Source.position)).where(Source.city_id == source.city_id)).one()
            source.position = 0 if last is None else last + 1
            s.add(source)
            s.commit()
            s.refresh(source)
            return source

    def get(self, source_id: int) -> Source:
        with self._db.session() as s:
            source = s.get(Source, source_id)
        if source is None:
            raise KeyError(source_id)
        return source

    def in_city(self, city_id: int) -> list[Source]:
        with self._db.session() as s:
            return list(s.exec(select(Source).where(Source.city_id == city_id).order_by(col(Source.position), col(Source.id))))

    def reorder(self, city_id: int, ids: list[int]) -> list[Source]:
        """Puts the city's sources in the given order; every source of the city, paused ones too, is listed once."""
        with self._db.session() as s:
            here = {source.id: source for source in s.exec(select(Source).where(Source.city_id == city_id))}
            if sorted(ids) != sorted(here):
                raise ValueError("The order must list every source of the city, each once")
            for position, source_id in enumerate(ids):
                here[source_id].position = position
                s.add(here[source_id])
            s.commit()
        return self.in_city(city_id)

    def paused_ids(self, city_id: int) -> set[int]:
        with self._db.session() as s:
            return set(s.exec(select(Source.id).where(Source.city_id == city_id, col(Source.paused).is_(True))))

    def change(self, source_id: int, **fields: Any) -> Source:
        with self._db.session() as s:
            source = s.get(Source, source_id)
            if source is None:
                raise KeyError(source_id)
            source.sqlmodel_update(fields)
            s.add(source)
            s.commit()
            s.refresh(source)
            return source

    def delete(self, source_id: int) -> None:
        with self._db.session() as s:
            source = s.get(Source, source_id)
            if source is not None:
                s.delete(source)
                s.commit()

    def record_success(self, source_id: int) -> None:
        self.change(source_id, last_refreshed_at=_now(), last_error=None)

    def record_error(self, source_id: int, error: str) -> None:
        self.change(source_id, last_refreshed_at=_now(), last_error=error)

    def recount_events(self, events: EventRepository) -> None:
        with self._db.session() as s:
            for source in s.exec(select(Source)):
                source.events_found = len(events.ids_of_source(source.id))
                s.add(source)
            s.commit()


class InstagramRepository:
    """What is read from each Instagram source."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, source_id: int, reading: InstagramReading) -> None:
        with self._db.session() as s:
            s.add(InstagramProfile(source_id=source_id, **reading.model_dump()))
            s.commit()

    def reading(self, source_id: int) -> InstagramReading:
        return self.readings([source_id])[source_id]

    def change(self, source_id: int, reading: InstagramReading) -> InstagramReading:
        with self._db.session() as s:
            profile = s.get(InstagramProfile, source_id)
            if profile is None:
                raise KeyError(source_id)
            profile.posts, profile.stories = reading.posts, reading.stories
            s.add(profile)
            s.commit()
        return reading

    def readings(self, source_ids: Iterable[int]) -> dict[int, InstagramReading]:
        with self._db.session() as s:
            rows = s.exec(select(InstagramProfile).where(col(InstagramProfile.source_id).in_(list(source_ids))))
            return {p.source_id: InstagramReading(posts=p.posts, stories=p.stories) for p in rows}


class WebRepository:
    """Website sources: how each is read, and every page of it seen so far."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def add_site(self, site: WebSite) -> WebSite:
        with self._db.session() as s:
            s.add(site)
            s.commit()
            s.refresh(site)
            return site

    def save_site(self, site: WebSite) -> WebSite:
        with self._db.session() as s:
            site = s.merge(site)
            s.commit()
            s.refresh(site)
            return site

    def site(self, source_id: int) -> WebSite:
        with self._db.session() as s:
            site = s.get(WebSite, source_id)
        if site is None:
            raise KeyError(source_id)
        return site

    def pages(self, source_id: int) -> dict[str, WebPage]:
        with self._db.session() as s:
            return {p.url: p for p in s.exec(select(WebPage).where(WebPage.source_id == source_id))}

    def page_facts(self, page_id: int) -> PageFacts | None:
        with self._db.session() as s:
            page = s.get(WebPage, page_id)
        if page is None or not page.is_event or not page.has_facts or page.start_day is None:
            return None
        return PageFacts(
            start_date=page.start_day,
            start_time=page.start_time,
            end_date=page.end_day,
            venue=page.venue,
            address=page.address,
            price=page.price,
            currency=page.currency,
        )

    def save_page(self, page: WebPage) -> WebPage:
        with self._db.session() as s:
            page = s.merge(page)
            s.commit()
            s.refresh(page)
            return page


class PostRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    SKIPPED = "skipped"
    _NOT_STORED = frozenset({"image_urls", "video_urls", "video_covers", "read"})

    def add_new(self, source_id: int, post: CollectedPost, image_paths: list[str], linked: bool = False) -> bool:
        with self._db.session() as s:
            if s.exec(select(Post.id).where(Post.source_id == source_id, Post.external_id == post.external_id)).first():
                return False
            fields = post.model_dump(exclude=self._NOT_STORED)
            if not post.read:
                fields |= {"processed_at": _now(), "read_with": self.SKIPPED}
            s.add(Post(source_id=source_id, image_paths=image_paths, linked=linked, **fields))
            s.commit()
            return True

    def add_foreign(self, source_id: int, post: CollectedPost, image_paths: list[str]) -> bool:
        """A post of a channel that is no source, kept under the source that links to it."""
        with self._db.transaction(), self._db.session() as s:
            if s.exec(select(ForeignPost.id).where(ForeignPost.url == post.url)).first():
                return False
            foreign = ForeignPost(url=post.url)
            s.add(foreign)
            s.flush()
            fields = post.model_dump(exclude=self._NOT_STORED | {"external_id"})
            s.add(Post(source_id=source_id, external_id=-foreign.id, image_paths=image_paths, linked=True, **fields))
            s.commit()
            return True

    def stored(self, links: Iterable[TelegramPostLink]) -> set[str]:
        """Keys of the linked posts that are kept already, under any source."""
        keys = [link.key for link in links]
        with self._db.session() as s:
            return {url.lower() for url in s.exec(select(Post.url).where(func.lower(Post.url).in_(keys)))}

    def replace_text(self, post_id: int, text: str) -> None:
        """New facts of the same post, read again at the next refresh; a post the user merged or split by hand stays."""
        with self._db.session() as s:
            if s.exec(select(Mention.id).where(Mention.post_id == post_id, Mention.locked == True)).first():  # noqa: E712
                return
        self._change(post_id, text=text, processed_at=None, process_error=None)

    def id_of(self, source_id: int, external_id: int) -> int | None:
        with self._db.session() as s:
            return s.exec(select(Post.id).where(Post.source_id == source_id, Post.external_id == external_id)).first()

    def known_ids(self, source_id: int) -> set[int]:
        with self._db.session() as s:
            return set(s.exec(select(Post.external_id).where(Post.source_id == source_id)))

    def unprocessed(self, source_ids: Iterable[int]) -> list[Post]:
        with self._db.session() as s:
            query = select(Post).where(col(Post.processed_at).is_(None), col(Post.source_id).in_(list(source_ids)))
            return list(s.exec(query.order_by(Post.published_at)))

    STORY_DAYS = 30
    _NO_INSTAGRAM: dict[int, InstagramReading] = {}

    def to_read(
        self, source_ids: Iterable[int], rules: str, recent: int, today: date, instagram: dict[int, InstagramReading] = _NO_INSTAGRAM
    ) -> list[Post]:
        """Posts never read, and those read with other rules, in the user's order of sources and newest first inside one:
        the latest `recent` of every channel or Instagram profile, the Instagram stories of the last 30 days (counted from the start of `today`, UTC), and the pages of websites
        whose events are still ahead.

        A post whose events the user merged or split by hand is not read again: their decision stays.
        A kind an Instagram source has turned off is never read, not even when it is new.
        """
        ids = list(source_ids)
        with self._db.session() as s:
            curated = set(s.exec(select(Mention.post_id).where(Mention.locked == True)))  # noqa: E712
            chosen = {p.id: p for p in self.unprocessed(ids)}
            kinds = {i: k for i, k in s.exec(select(Source.id, Source.kind).where(col(Source.id).in_(ids))).all()}
            for source_id in (i for i in ids if kinds.get(i) == SourceKind.TELEGRAM):
                latest = s.exec(select(Post).where(Post.source_id == source_id).order_by(col(Post.published_at).desc()).limit(recent))
                chosen |= {p.id: p for p in latest if p.read_with != rules and p.id not in curated}
            for source_id in (i for i in ids if kinds.get(i) == SourceKind.INSTAGRAM):
                reading = instagram.get(source_id, InstagramReading())
                posts = s.exec(select(Post).where(Post.source_id == source_id).order_by(col(Post.published_at).desc())).all()
                stories = [p for p in posts if InstagramUrls.is_story(p.url)]
                plain = [p for p in posts if not InstagramUrls.is_story(p.url)]
                for post in (stories if not reading.stories else []) + (plain if not reading.posts else []):
                    chosen.pop(post.id, None)
                cutoff = datetime.combine(today - timedelta(days=self.STORY_DAYS), time.min, tzinfo=UTC)
                fresh = [p for p in stories if p.published_at.replace(tzinfo=p.published_at.tzinfo or UTC) >= cutoff]
                again = (plain[:recent] if reading.posts else []) + (fresh if reading.stories else [])
                chosen |= {p.id: p for p in again if p.read_with not in (rules, self.SKIPPED) and p.id not in curated}
            others = [i for i in ids if kinds.get(i) not in (SourceKind.TELEGRAM, SourceKind.INSTAGRAM)]
            ahead = (
                select(Post)
                .join(WebPage, (WebPage.id == Post.external_id) & (WebPage.source_id == Post.source_id))
                .where(col(Post.source_id).in_(others), func.coalesce(WebPage.end_day, WebPage.start_day) >= today)
            )
            chosen |= {p.id: p for p in s.exec(ahead).unique() if p.read_with != rules and p.id not in curated}
            positions = dict(s.exec(select(Source.id, Source.position).where(col(Source.id).in_(ids))).all())
        newest_first = sorted(chosen.values(), key=lambda p: p.published_at, reverse=True)
        return sorted(newest_first, key=lambda p: (positions.get(p.source_id, 0), p.source_id))

    def own_handles(self, source_ids: Iterable[int]) -> set[str]:
        """The handles channels publish their latest posts under: a renamed channel keeps its old handle as a source.
        SQLite takes the bare url from the row max() picks."""
        with self._db.session() as s:
            query = select(Post.url, func.max(Post.id)).where(col(Post.source_id).in_(list(source_ids))).group_by(Post.source_id)
            return {handle.lower() for url, _ in s.exec(query) if (handle := TelegramUrls.handle_of_post(url))}

    def get(self, post_id: int) -> Post:
        with self._db.session() as s:
            post = s.get(Post, post_id)
        if post is None:
            raise KeyError(post_id)
        return post

    def mark_processed(self, post_id: int, rules: str) -> None:
        self._change(post_id, processed_at=_now(), process_error=None, read_with=rules)

    def mark_failed(self, post_id: int, error: str) -> None:
        self._change(post_id, process_error=error)

    def _change(self, post_id: int, **fields: Any) -> None:
        with self._db.session() as s:
            post = s.get(Post, post_id)
            post.sqlmodel_update(fields)
            s.add(post)
            s.commit()


class PhotoTextRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def of(self, images: Iterable[str]) -> dict[str, PhotoText]:
        with self._db.session() as s:
            return {t.image: t for t in s.exec(select(PhotoText).where(col(PhotoText.image).in_(list(images))))}

    def save(self, texts: Iterable[PhotoText]) -> None:
        with self._db.session() as s:
            for text in texts:
                s.merge(text)
            s.commit()


class TagRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def all(self) -> list[Tag]:
        with self._db.session() as s:
            return list(s.exec(select(Tag).order_by(Tag.is_fallback, Tag.position)))

    def fallback(self) -> str:
        return next(t.name for t in self.all() if t.is_fallback)

    def has_fallback(self) -> bool:
        with self._db.session() as s:
            return s.exec(select(Tag.id).where(Tag.is_fallback == True)).first() is not None  # noqa: E712

    def seed(self, names: list[str], fallback: str) -> None:
        """Puts the given tags after the ones the user added already, and the fallback last."""
        with self._db.session() as s:
            present = {t.name.casefold(): t for t in s.exec(select(Tag))}
            position = max((t.position for t in present.values()), default=-1) + 1
            for name in names:
                if name.casefold() not in present:
                    s.add(Tag(name=name, position=position))
                    position += 1
            if fallback.casefold() in present:
                present[fallback.casefold()].is_fallback = True
                present[fallback.casefold()].position = position
                s.add(present[fallback.casefold()])
            else:
                s.add(Tag(name=fallback, position=position, is_fallback=True))
            s.commit()

    def get(self, tag_id: int) -> Tag:
        with self._db.session() as s:
            tag = s.get(Tag, tag_id)
            if tag is None:
                raise KeyError(tag_id)
            return tag

    def add(self, name: str, description: str = "") -> Tag:
        with self._db.session() as s:
            if any(t.name.casefold() == name.casefold() for t in s.exec(select(Tag))):
                raise ValueError(f"There is a tag \"{name}\" already")
            position = max((t.position for t in s.exec(select(Tag).where(Tag.is_fallback == False))), default=-1) + 1  # noqa: E712
            tag = Tag(name=name, description=description, position=position)
            s.add(tag)
            s.commit()
            s.refresh(tag)
            return tag

    def hidden(self) -> HiddenTags:
        tags = self.all()
        return HiddenTags(
            hidden=frozenset(t.name for t in tags if t.visibility is TagVisibility.HIDDEN),
            always=frozenset(t.name for t in tags if t.visibility is TagVisibility.ALWAYS_HIDDEN),
        )

    def set_visibility(self, tag_id: int, visibility: TagVisibility) -> Tag:
        with self._db.session() as s:
            tag = s.get(Tag, tag_id)
            if tag is None:
                raise KeyError(tag_id)
            tag.visibility = visibility
            s.add(tag)
            s.commit()
            s.refresh(tag)
            return tag

    def reorder(self, ids: list[int]) -> list[Tag]:
        """Puts the tags in the given order. The fallback tag stays last whatever the list says."""
        with self._db.session() as s:
            ordinary = {t.id: t for t in s.exec(select(Tag).where(Tag.is_fallback == False))}  # noqa: E712
            if sorted(ids) != sorted(ordinary):
                raise ValueError("The order must list every tag except the fallback tag, each once")
            for position, tag_id in enumerate(ids):
                ordinary[tag_id].position = position
                s.add(ordinary[tag_id])
            s.commit()
        return self.all()

    def describe(self, tag_id: int, description: str) -> Tag:
        with self._db.session() as s:
            tag = s.get(Tag, tag_id)
            if tag is None:
                raise KeyError(tag_id)
            tag.description = description
            s.add(tag)
            s.commit()
            s.refresh(tag)
            return tag

    def delete(self, tag_id: int) -> None:
        """Takes a tag off the list: Claude no longer puts it, and cards that have it keep it."""
        with self._db.session() as s:
            tag = s.get(Tag, tag_id)
            if tag is None:
                raise KeyError(tag_id)
            if tag.is_fallback:
                raise ValueError(f"\"{tag.name}\" goes on events no other tag fits and cannot be deleted")
            s.delete(tag)
            s.commit()

    def rename(self, tag_id: int, name: str) -> Tag:
        """Renames a tag on every card and every post reading, so a card built again keeps the new name."""
        with self._db.session() as s:
            tag = s.get(Tag, tag_id)
            if tag is None:
                raise KeyError(tag_id)
            taken = next((t for t in s.exec(select(Tag)) if t.name.casefold() == name.casefold() and t.id != tag_id), None)
            if taken is not None:
                raise ValueError(f"There is a tag \"{taken.name}\" already")
            old, tag.name = tag.name, name
            s.add(tag)
            for event in s.exec(select(Event)):
                if old in event.tags:
                    event.tags = [name if t == old else t for t in event.tags]
                    s.add(event)
            for mention in s.exec(select(Mention)).unique():
                if old in mention.data.tags:
                    data = mention.data.model_copy(update={"tags": [name if t == old else t for t in mention.data.tags]})
                    mention.data = data
                    s.add(mention)
            s.commit()
            s.refresh(tag)
            return tag


class MentionRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, post_id: int, item_index: int, data: ExtractedEvent, image_index: int | None) -> Mention:
        with self._db.session() as s:
            mention = Mention(post_id=post_id, item_index=item_index, data=data, image_index=image_index)
            s.add(mention)
            s.commit()
            s.refresh(mention)
            return mention

    def get(self, mention_id: int) -> Mention:
        with self._db.session() as s:
            mention = s.get(Mention, mention_id)
        if mention is None:
            raise KeyError(mention_id)
        return mention

    def unassigned(self, source_ids: Iterable[int]) -> list[Mention]:
        with self._db.session() as s:
            query = (
                select(Mention)
                .join(Post)
                .where(col(Mention.event_id).is_(None), col(Post.source_id).in_(list(source_ids)))
                .order_by(Post.published_at, Mention.item_index)
            )
            return list(s.exec(query).unique())

    def of_post(self, post_id: int) -> list[Mention]:
        with self._db.session() as s:
            return list(s.exec(select(Mention).where(Mention.post_id == post_id).order_by(Mention.item_index)).unique())

    def with_details_link(self) -> list[Mention]:
        """Carded mentions that link to a post about their event, except those the user placed by hand."""
        with self._db.session() as s:
            query = select(Mention).where(
                func.json_extract(Mention.data, "$.details_url").is_not(None), col(Mention.event_id).is_not(None), Mention.locked == False  # noqa: E712
            )
            return list(s.exec(query).unique())

    def of_linked_post(self, link: TelegramPostLink) -> list[Mention]:
        with self._db.session() as s:
            query = select(Mention).join(Post, Post.id == Mention.post_id).where(func.lower(Post.url) == link.key)
            return list(s.exec(query.order_by(Mention.item_index)).unique())

    def of_posts_with_photoless(self) -> list[list[Mention]]:
        """The mentions of every post where some event has no photo, post by post."""
        with self._db.session() as s:
            lacking = select(Mention.post_id).where(col(Mention.image_index).is_(None))
            query = select(Mention).where(col(Mention.post_id).in_(lacking)).order_by(Mention.post_id, Mention.item_index)
            mentions = list(s.exec(query).unique())
        return [list(group) for _, group in groupby(mentions, key=lambda m: m.post_id)]

    def set_image(self, mention_id: int, image_index: int) -> None:
        with self._db.session() as s:
            mention = s.get(Mention, mention_id)
            mention.image_index = image_index
            s.add(mention)
            s.commit()

    def replace(self, mention_id: int, data: ExtractedEvent, image_index: int | None) -> None:
        with self._db.session() as s:
            mention = s.get(Mention, mention_id)
            mention.data, mention.image_index = data, image_index
            s.add(mention)
            s.commit()

    def delete(self, mention_id: int) -> None:
        with self._db.session() as s:
            s.delete(s.get(Mention, mention_id))
            s.commit()

    def shared_posts(self, post_ids: Iterable[int]) -> frozenset[int]:
        """Of these posts, the ones behind more than one event."""
        with self._db.session() as s:
            query = select(Mention.post_id).where(col(Mention.post_id).in_(list(post_ids))).group_by(Mention.post_id).having(func.count() > 1)
            return frozenset(s.exec(query))

    def of_event(self, event_id: int) -> list[Mention]:
        with self._db.session() as s:
            query = select(Mention).join(Post).where(Mention.event_id == event_id).order_by(Post.published_at)
            return list(s.exec(query).unique())

    def assign(self, mention_id: int, event_id: int, locked: bool = False) -> None:
        with self._db.session() as s:
            mention = s.get(Mention, mention_id)
            mention.event_id = event_id
            mention.locked = mention.locked or locked
            s.add(mention)
            s.commit()


class PlaceRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, city_id: int, post_id: int, place: ExtractedPlace) -> None:
        with self._db.session() as s:
            s.add(Place(city_id=city_id, post_id=post_id, **place.model_dump()))
            s.commit()

    def forget_post(self, post_id: int) -> None:
        with self._db.session() as s:
            for place in s.exec(select(Place).where(Place.post_id == post_id)).unique():
                s.delete(place)
            s.commit()

    def in_city(self, city_id: int) -> list[Place]:
        with self._db.session() as s:
            return list(s.exec(select(Place).where(Place.city_id == city_id).order_by(Place.name)).unique())


class PotentialSourceRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def note(self, city_id: int, post_id: int, handles: dict[str, ChannelLink]) -> None:
        """What the post points to now replaces what it pointed to when read before.
        A processed channel takes no more posts; an unprocessed one no post points to anymore goes away."""
        with self._db.session() as s:
            for link in s.exec(select(PotentialSourcePost).where(PotentialSourcePost.post_id == post_id)).unique():
                s.delete(link)
            s.flush()
            for handle, via in handles.items():
                found = self._find(s, city_id, handle) or PotentialSource(city_id=city_id, handle=handle, found_at=_now())
                if found.processed:
                    continue
                s.add(found)
                s.flush()
                s.add(PotentialSourcePost(potential_source_id=found.id, post_id=post_id, via=via))
            s.flush()
            linked = select(PotentialSourcePost.potential_source_id)
            orphans = select(PotentialSource).where(PotentialSource.processed == False, col(PotentialSource.id).not_in(linked))  # noqa: E712
            for orphan in s.exec(orphans):
                s.delete(orphan)
            s.commit()

    def in_city(self, city_id: int) -> list[tuple[PotentialSource, list[PotentialSourcePost]]]:
        with self._db.session() as s:
            found = list(s.exec(select(PotentialSource).where(PotentialSource.city_id == city_id)))
            ids = [p.id for p in found]
            links = s.exec(select(PotentialSourcePost).where(col(PotentialSourcePost.potential_source_id).in_(ids))).unique()
            by_source: dict[int, list[PotentialSourcePost]] = {}
            for link in links:
                by_source.setdefault(link.potential_source_id, []).append(link)
            return [(p, by_source.get(p.id, [])) for p in found]

    def get(self, potential_id: int) -> PotentialSource:
        with self._db.session() as s:
            found = s.get(PotentialSource, potential_id)
        if found is None:
            raise KeyError(potential_id)
        return found

    def mark(self, potential_id: int, processed: bool) -> PotentialSource:
        with self._db.session() as s:
            found = s.get(PotentialSource, potential_id)
            if found is None:
                raise KeyError(potential_id)
            found.processed = processed
            s.add(found)
            s.commit()
            s.refresh(found)
            return found

    @staticmethod
    def _find(s: Any, city_id: int, handle: str) -> PotentialSource | None:
        query = select(PotentialSource).where(PotentialSource.city_id == city_id, func.lower(PotentialSource.handle) == handle.lower())
        return s.exec(query).first()


class EventRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def create(self, city_id: int, facts: EventFacts) -> Event:
        return self.save(Event(city_id=city_id, **facts.facts()))

    def retag(self, event_id: int, tags: list[str]) -> None:
        """Gives a card new tags, and its announcements too, so a card built again from them keeps the tags."""
        with self._db.session() as s:
            event = s.get(Event, event_id)
            if event is None:
                raise KeyError(event_id)
            event.tags = tags
            s.add(event)
            for mention in s.exec(select(Mention).where(Mention.event_id == event_id)).unique():
                mention.data = mention.data.model_copy(update={"tags": tags})
                s.add(mention)
            s.commit()

    def save(self, event: Event) -> Event:
        with self._db.session() as s:
            event = s.merge(event)
            s.commit()
            s.refresh(event)
            return event

    def get(self, event_id: int) -> Event:
        with self._db.session() as s:
            event = s.get(Event, event_id)
        if event is None:
            raise KeyError(event_id)
        return event

    def in_city(self, city_id: int) -> list[Event]:
        with self._db.session() as s:
            return list(s.exec(select(Event).where(Event.city_id == city_id).order_by(Event.start_date, Event.start_time)))

    def near(self, city_id: int, start: date, end: date) -> list[Event]:
        """Events that may overlap [start, end]; recurring ones are always included."""
        with self._db.session() as s:
            ends = col(Event.end_date)
            query = select(Event).where(
                Event.city_id == city_id,
                or_(
                    col(Event.rrule).is_not(None),
                    (col(Event.start_date) <= end) & (or_(ends >= start, ends.is_(None) & (col(Event.start_date) >= start))),
                ),
            )
            return list(s.exec(query))

    def ids_of_source(self, source_id: int) -> set[int]:
        with self._db.session() as s:
            return {event.id for event in s.exec(select(Event)) if source_id in event.source_ids}

    def delete(self, event_id: int) -> None:
        with self._db.session() as s:
            event = s.get(Event, event_id)
            if event is not None:
                s.delete(event)
                s.commit()

    def set_mark(self, event_id: int, mark: Mark) -> Event:
        event = self.get(event_id)
        event.sqlmodel_update(mark.model_dump(include=set(Mark.model_fields)))
        event.marked_at = _now()
        return self.save(event)

    def set_collections(self, event_id: int, collection_ids: Iterable[int]) -> Event:
        event = self.get(event_id)
        event.collection_ids = sorted(set(collection_ids))
        return self.save(event)


class CollectionRepository:
    """The user's collections; an event lists the ones it is in."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def listed(self) -> list[CollectionPublic]:
        with self._db.session() as s:
            collections = list(s.exec(select(Collection).order_by(Collection.position, Collection.id)))
            sizes = {c.id: 0 for c in collections}
            for ids in s.exec(select(Event.collection_ids)):
                for collection_id in ids or []:
                    if collection_id in sizes:
                        sizes[collection_id] += 1
        return [CollectionPublic(id=c.id, name=c.name, size=sizes[c.id]) for c in collections]

    def ids(self) -> set[int]:
        with self._db.session() as s:
            return set(s.exec(select(Collection.id)))

    def add(self, name: str) -> CollectionPublic:
        with self._db.session() as s:
            present = list(s.exec(select(Collection)))
            self._check_free(present, name)
            collection = Collection(name=name, position=max((c.position for c in present), default=-1) + 1)
            s.add(collection)
            s.commit()
            s.refresh(collection)
            return CollectionPublic(id=collection.id, name=collection.name, size=0)

    def rename(self, collection_id: int, name: str) -> CollectionPublic:
        with self._db.session() as s:
            collection = s.get(Collection, collection_id)
            if collection is None:
                raise KeyError(collection_id)
            self._check_free([c for c in s.exec(select(Collection)) if c.id != collection_id], name)
            collection.name = name
            s.add(collection)
            s.commit()
        return next(c for c in self.listed() if c.id == collection_id)

    def delete(self, collection_id: int) -> None:
        """Takes the collection out of every event that is in it; the events themselves stay."""
        with self._db.session() as s:
            collection = s.get(Collection, collection_id)
            if collection is None:
                raise KeyError(collection_id)
            for event in s.exec(select(Event)):
                if collection_id in event.collection_ids:
                    event.collection_ids = [i for i in event.collection_ids if i != collection_id]
                    s.add(event)
            s.delete(collection)
            s.commit()

    @staticmethod
    def _check_free(present: list[Collection], name: str) -> None:
        if any(c.name.casefold() == name.casefold() for c in present):
            raise ValueError(f"There is a collection \"{name}\" already")


class DevNoteRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def add(self, event_id: int, text: str) -> DevNote:
        note = DevNote(event_id=event_id, text=text, created_at=_now())
        with self._db.session() as session:
            session.add(note)
            session.commit()
            session.refresh(note)
        return note
