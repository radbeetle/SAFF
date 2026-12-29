# AI-assisted development disclosure

## Development disclosure

SAFF was created and developed by radbeetle using AI-assisted programming
tools.

The project began with my own experiments in manually retargeting Skyrim
animations to Fallout 4. I understood the process, but wanted to automate the
considerable amount of repetitive work involved.

AI tools were used extensively for code implementation, technical research,
debugging, automated testing and documentation. I directed the development
process, established the requirements, reviewed results, made design and
compatibility decisions, and performed manual testing in Fallout 4.

SAFF itself does not use generative AI to convert or create animations. It
performs conventional skeletal retargeting and Havok animation data
conversion. No AI-generated game assets, textures, audio or voices are part of
SAFF.

## AI-assisted work present in SAFF

- Python backend, retargeting and GUI implementation.
- Build, Qt minimization, fixture-generation, qualification and audit tooling.
- User and developer documentation.
- Final branding layout, packaging and release-preparation documentation.
- The separate original About SAFF flower illustration described below.

Earlier development records indicate ChatGPT-assisted animation research and
fixture work, and the final branding, packaging and release-preparation work
used the OpenCode agent harness. Development was iterative and collaborative,
so no file-by-file AI attribution or complete historical model/version
inventory is claimed. Human-directed requirements, architecture, compatibility
policy, review, acceptance decisions and manual Fallout 4 testing were led by
radbeetle.

## Separate disclosure: About SAFF illustration

The original saffron flower illustration shown in the About SAFF dialog was
created specifically for SAFF during development discussions with Linden. It
is an AI-assisted original illustration, stored in source form at
[`assets/about_flower.svg`](assets/about_flower.svg) and shipped as a PNG
resource (`Generalized/gui/about_flower.png`) so the application does not
require QtSvg. It is separate from the owner-supplied recoloured saffron
flower application icon (`saff_icon_new.png`), whose licensing permissions
the owner confirmed. The About illustration is not used as the application
icon.

## Nexus Mods classification

Nexus Mods' [AI Policy Changes 2026](https://help.nexusmods.com/article/180-ai-policy-changes-2026)
and [File Submission Guidelines](https://help.nexusmods.com/article/28-file-submission-guidelines#Generative_AI_Tagging_and_Categorisation)
require accurate disclosure for generative-AI use. The AI-Assisted category is
defined for developer-led work with *limited* AI involvement; because AI tools
were used extensively for code implementation, research, debugging, testing
and documentation throughout SAFF's development, the recommended
classification is **AI-Generated Content** alongside the human-directed
development and manual testing described above. The classification applied to
the Nexus Mods page is confirmed by the author at publication.

New Nexus Mods AI disclosure requirements take effect on 2 January 2027.
Private development transcripts and private qualification evidence are not
published with SAFF.
