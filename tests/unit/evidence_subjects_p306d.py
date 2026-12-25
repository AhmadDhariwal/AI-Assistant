"""Subjects for evidence selection, written before any ranking change and not adjusted since.

Each page is synthetic and imitates extracted documentation: an introduction, the old form, the
answer, errors and a changelog. ``statement`` and ``example`` must be selected. ``distractors``
must not be.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Subject:
    question: str
    title: str
    page: str
    statement: str
    example: str
    distractors: tuple[str, ...]


SUBJECTS: dict[str, Subject] = {
    "command_line_tool": Subject(
        question="How do I use the packr command to create a compressed archive? Show an example.",
        title="packr manual",
        page="""packr manual

Introduction

packr is an archive tool that was created because older archive tools were slow and hard to
script. It allows teams to create a compressed archive of a project, which means that backups
are smaller. Many people find that a compressed archive is the easiest way to share files.

Why packr exists

The packr command is designed for automation. Earlier archive tools required several commands to
create one compressed archive, and this was a frequent source of mistakes because each command
had its own options. packr was introduced so that one command is enough.

Previous releases

Before version 3, a compressed archive was created with two commands.

packr-tar project project.tar
packr-zip project.tar

Creating archives

To create a compressed archive, run packr create with the archive name followed by the files or
directories to add. The compression level is set with --level and defaults to 6.

packr create --level 9 backup.pkr src docs

Troubleshooting

packr: error: archive already exists
packr: error: cannot create compressed archive: permission denied
packr: error: unknown compression level

Changelog

3.2.0 packr create accepts --level
3.1.0 packr command shows a compressed archive summary
3.0.0 packr create replaces packr-tar and packr-zip
""",
        statement="run packr create with the archive name followed by the files",
        example="packr create --level 9 backup.pkr src docs",
        distractors=("packr-tar project", "permission denied", "3.1.0", "was introduced so that"),
    ),
    "configuration_format": Subject(
        question="Lumen config file syntax for a retry policy, with sources",
        title="Lumen configuration reference",
        page="""Lumen configuration reference

Overview

Lumen is a job runner. A retry policy is important because networks fail, and a retry policy
allows a job to recover without an operator. The config file is the place where every retry
policy is stored, which means that a policy can be reviewed like any other file.

Background

Lumen originally had no config file. Operators described the retry policy in environment
variables, which was confusing because the syntax for a list differed between shells. The config
file was designed to remove this confusion.

Legacy format

In Lumen 1 the retry policy was written as a single line. This format is deprecated.

retry_policy = "3,10s,exponential"

Retry policy

A retry policy is declared in a table named retry under the job name. The table contains the
keys attempts, delay and backoff, and each key is optional.

[jobs.upload.retry]
attempts = 3
delay = "10s"
backoff = "exponential"

Invalid configuration

error: retry policy: attempts must be a positive integer
error: retry policy: unknown key in config file
error: config file syntax: expected a table

Release notes

2.4.0 retry policy accepts backoff
2.1.0 config file syntax for retry tables
2.0.0 config file replaces environment variables
""",
        statement="A retry policy is declared in a table named retry",
        example="[jobs.upload.retry]\nattempts = 3",
        distractors=('"3,10s,exponential"', "unknown key", "2.1.0", "originally had no config"),
    ),
    "haiku": Subject(
        question="What is the form of an English haiku? Give an example.",
        title="English haiku guide",
        page="""English haiku guide

Introduction

The English haiku is popular because it is short, and it allows a writer to describe one moment.
A haiku is often the first poem that students write, which means that many guides exist. The
haiku is known for its calm subjects, such as weather, animals and seasons.

History

The haiku comes from Japan, where it developed from the opening verse of a longer linked poem.
English writers became interested in the haiku during the twentieth century, because translated
collections introduced its form to a new audience.

The older form

Before the modern form was common, English translators wrote a haiku as a rhymed couplet.

The ancient pond lies still and deep,
A frog jumps in and breaks its sleep.

Writing a haiku

An English haiku consists of three lines, with five syllables in the first line, seven in the
second and five in the third. The poem does not rhyme and usually names a season.

Rain on the tin roof
a sparrow waits by the door
for the clouds to part

Common mistakes

Counting words instead of syllables is an error in a haiku.
Rhyming every line is an error in an English haiku.
Explaining the haiku in a fourth line is an error.

Revision history

2024-03-01 English haiku example added
2023-11-12 haiku form section rewritten
2023-02-20 first version of the haiku guide
""",
        statement="An English haiku consists of three lines",
        example="Rain on the tin roof",
        distractors=("The ancient pond", "is an error", "2023-11-12", "comes from Japan"),
    ),
    "http_header": Subject(
        question="Research the Cache-Control header syntax and summarize it with cited sources",
        title="Cache-Control header",
        page="""Cache-Control header

About this page

Caching is useful because it reduces traffic. The Cache-Control header is the main tool that a
server has to influence caching, and it allows a site to respond quickly. Understanding the
Cache-Control header is an important step for every web developer.

Motivation

Servers once had little control over shared caches. The Cache-Control header was introduced
because the earlier header could only carry a date, which caused problems when clocks differed.

Before Cache-Control

Older servers used the Expires header, which carries a date instead of a duration.

Expires: Wed, 21 Oct 2026 07:28:00 GMT

Syntax

The Cache-Control header contains one or more directives separated by commas. A directive with
an argument is written as the directive name, an equals sign and the value in seconds.

Cache-Control: public, max-age=3600

Interpretation by proxies

A shared proxy is allowed to store a response when the Cache-Control header permits it. The
proxy calculates an age for the stored response, and this age is used to decide whether the
response is fresh. Private responses are stored only by the browser.

Errors

Cache-Control: max-age=ten is an invalid directive value
Cache-Control: public private is an invalid directive list
Cache-Control: =60 is an invalid directive name

Change history

1.3 Cache-Control header syntax table updated
1.2 Cache-Control examples added
1.1 Expires section moved
""",
        statement="contains one or more directives separated by commas",
        example="Cache-Control: public, max-age=3600",
        distractors=("Wed, 21 Oct", "is an invalid directive", "1.2 Cache", "was introduced"),
    ),
    "sql_statement": Subject(
        question="SQL upsert statement usage documentation",
        title="Upsert in the Quill database",
        page="""Upsert in the Quill database

Summary

An upsert is a statement that inserts a row or updates the existing one. An upsert is useful
because it avoids a race between two clients, and it means that an application needs only one SQL
statement. Upsert support is one of the most requested SQL features.

Rationale

Applications used to read a row first and then decide between two statements. This was slow, and
it was unsafe because another client could insert the row in between. The upsert statement was
added to solve this problem.

Old approach

Previously an upsert was emulated with two SQL statements in a transaction.

UPDATE stock SET qty = 5 WHERE sku = 'A1';
INSERT INTO stock SELECT 'A1', 5 WHERE changes() = 0;

Usage

Add an ON CONFLICT clause to an INSERT statement to make it an upsert. The clause names the
unique column, followed by DO UPDATE SET and the new values.

INSERT INTO stock (sku, qty) VALUES ('A1', 5)
ON CONFLICT (sku) DO UPDATE SET qty = excluded.qty;

Failure cases

error: upsert statement: no unique index on column
error: upsert statement: column is ambiguous
error: SQL statement: syntax error near CONFLICT

Version history

9.5 SQL upsert statement added
9.6 upsert statement accepts a WHERE clause
10.1 upsert usage counters
""",
        statement="Add an ON CONFLICT clause to an INSERT statement",
        example="INSERT INTO stock (sku, qty) VALUES ('A1', 5)\nON CONFLICT",
        distractors=("changes() = 0", "is ambiguous", "accepts a WHERE", "used to read a row"),
    ),
}
