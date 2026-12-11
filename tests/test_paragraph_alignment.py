from dataclasses import replace

import pytest
from test_document_layout import provider

from inkstruct.assets.resolver import AssetResolver
from inkstruct.document.editing import SourceSession
from inkstruct.document.flow_template import FlowTemplate, NamedField, PageLayout, TextFrame
from inkstruct.document.markdown import parse_markdown
from inkstruct.document.package import load_package, save_package
from inkstruct.document.schema import PageProfile, StyleProfile
from inkstruct.document.styles import FlowStyle
from inkstruct.document.template import Region
from inkstruct.layout.blocks import body_blocks, layout_markdown


def scoped(mode, text):
    return f"\\begin{{paragraphalign}}{{{mode}}}\n{text}\n\\end{{paragraphalign}}"


def lines(snapshot):
    result = []
    for page in snapshot.pages:
        groups = {}
        for fragment in page.fragments:
            if fragment.ink_bounds:
                groups.setdefault(fragment.line_index, []).append(fragment)
        result.append(tuple(tuple(group) for group in groups.values()))
    return result


@pytest.mark.parametrize('dialect', ['markdown'])
def test_independent_controls_and_exclusions(dialect):
    inside = '# 甲\n\n乙\n\n|甲|\n|---|\n|乙|\n\n![甲](a.png)\n\n$$\n1\n$$\n\n> 甲\n\n- 乙\n\n```\n\\end{paragraphalign}\n```\n\n丙'
    source = '甲\n' + scoped('right', inside) + '\n丁'
    document = parse_markdown(source, dialect=dialect)
    assert [b.paragraph_align for b in body_blocks(document) if b.node.kind == 'paragraph'] == [
        'left', 'right', 'left', 'left', 'right', 'left']
    assert not any(d.code.startswith('paragraph-align') for d in document.diagnostics)
    assert 'paragraphalign' not in ''.join(o.text for o in document.occurrences if o.span.start < source.index('```'))


@pytest.mark.parametrize(('text', 'diagnostic', 'line'), [
    ('\\begin{paragraphalign}{left}\n甲', 'missing-end', 0),
    (scoped('invalid', '甲'), 'option', 0),
    ('\\begin{paragraphalign}{left\n甲\n\\end{paragraphalign}', 'option', 0),
    (scoped('center', '甲\n' + scoped('right', '甲') + '\n甲'), 'nested', 2),
    ('\\end{paragraphalign}\n甲', 'unexpected-end', 0),
])
def test_invalid_range_keeps_default_and_reports_source_line(text, diagnostic, line):
    source = text.replace('\n', '\r\n')
    document = parse_markdown(source)
    expected = next(d for d in document.diagnostics if d.code == 'paragraph-align-' + diagnostic)
    assert source[expected.span.start:expected.span.end] == text.splitlines()[line]
    assert all(block.paragraph_align == 'justify' for block in body_blocks(document, FlowStyle(paragraph_align='justify')))


@pytest.mark.parametrize('mode', ['left', 'center', 'right'])
def test_placement_indent_and_wrapping_across_pages(mode):
    document = parse_markdown(scoped(mode, '甲' * 31 + '\n\n' + '丙' * 14) + '\n\n乙')
    resolver = AssetResolver(generated=provider('甲乙丙'))
    page = PageProfile(50, 35, 5)
    style = StyleProfile(em_mm=6, line_height_mm=8)
    flow = FlowStyle(first_line_indent_mm=10, paragraph_align='justify')
    assert [(block.paragraph_align, block.first_indent) for block in body_blocks(document, flow)] == [
        (mode, 0), (mode, 0), ('justify', 10)
    ]
    result = layout_markdown(document, resolver, page=page, style=style, flow=flow)
    by_page = lines(result)
    assert len(by_page) >= 2
    assert next(f for f in result.fragments if f.text == '乙').x_mm == pytest.approx(15)
    for char, count in [('甲', 31), ('丙', 14)]:
        visible = [line for group in by_page for line in group if line[0].text == char]
        assert sum(len(line) for line in visible) == count
        assert len(visible[0]) == len(visible[1])
        for line in visible:
            left, right = line[0].logical_bounds[0], line[-1].logical_bounds[2]
            if mode == 'left':
                assert left == pytest.approx(5) and right < 45
            elif mode == 'center':
                assert (left + right) / 2 == pytest.approx(25)
            else:
                assert right == pytest.approx(45)


@pytest.mark.parametrize('document_alignment', ['left', 'justify'])
def test_legacy_justify_keeps_document_layout_and_hides_both_commands(document_alignment):
    text = '甲' * 25 + '\n\n' + '丙' * 9
    opening = r'\begin{paragraphalign}{justify}'
    source = ('乙\n\n' + scoped('justify', text) + '\n\n乙').replace('\n', '\r\n')
    document = parse_markdown(source)
    reminder, = (d for d in document.diagnostics if d.code.startswith('paragraph-align-'))
    assert reminder.code == 'paragraph-align-legacy-justify'
    assert reminder.severity == 'warning'
    assert source[reminder.span.start:reminder.span.end] == opening
    assert '可删除' in reminder.message and '结束指令' in reminder.message
    assert ''.join(item.text for item in document.occurrences) == '乙' + '甲' * 25 + '丙' * 9 + '乙'

    flow = FlowStyle(paragraph_align=document_alignment, first_line_indent_mm=8)
    assert [(block.paragraph_align, block.first_indent) for block in body_blocks(document, flow)] == [
        (document_alignment, 8)
    ] * 4
    reference = parse_markdown('乙\n\n' + text + '\n\n乙')
    resolver = AssetResolver(generated=provider('甲乙丙'))
    settings = dict(page=PageProfile(50, 35, 5), style=StyleProfile(em_mm=6, line_height_mm=8), flow=flow)
    result = layout_markdown(document, resolver, **settings)
    plain = layout_markdown(reference, resolver, **settings)
    assert result.exportable and plain.exportable
    assert reminder in result.diagnostics

    def geometry(layout):
        return [(fragment.text, fragment.logical_bounds) for page in layout.pages for fragment in page.fragments]

    assert geometry(result) == geometry(plain)


def test_frame_width_and_saved_source_round_trip(tmp_path):
    frames = (TextFrame('first', 'First', Region('first', 5, 5, 33, 15)),
              TextFrame('second', 'Second', Region('second', 45, 5, 48, 35), order=2))
    template = FlowTemplate(kind='custom', width_mm=100, height_mm=70,
                            layouts=(PageLayout('body', 'Body', frames),), loop_pages=('body',))
    flow = FlowStyle(template=template, first_line_indent_mm=9)
    session = SourceSession(scoped('right', '甲甲甲\n\\framebreak\n甲甲') + '\n\n乙')
    style = StyleProfile()
    resolver = AssetResolver(generated=provider('甲乙'))

    def render(session, assets, flow):
        return layout_markdown(parse_markdown(session, field_blocks=True), assets, style=style, flow=flow)

    before = render(session, resolver, flow)
    assert before.exportable
    han = [line for group in lines(before) for line in group if line[0].text == '甲']
    assert [line[-1].logical_bounds[2] for line in han] == pytest.approx([38, 93])
    path = tmp_path / 'alignment.inkdoc'
    save_package(path, session, resolver, template.page, style, flow=flow)
    loaded = load_package(path)
    assert loaded.session.source == session.source
    assert render(loaded.session, loaded.resolver, loaded.flow) == before
    legacy = replace(flow, template=None)
    assert body_blocks(parse_markdown('甲'), legacy)[0].paragraph_align == 'left'


def test_named_fields_apply_alignment_inside_their_frames_and_validate_values():
    from inkstruct.document.paragraph_commands import apply_alignment, paragraph_selection, source_blocks

    frames = (
        TextFrame('body', 'Body', Region('body', 5, 40, 80, 35)),
        TextFrame('title', 'Title', Region('title', 20, 5, 60, 12), 'field', field_id='title'),
        TextFrame('amount', 'Amount', Region('amount', 10, 22, 20, 12), 'field', field_id='amount'),
        TextFrame('date', 'Date', Region('date', 40, 22, 50, 12), 'field', field_id='date'),
    )
    template = FlowTemplate(kind='custom', width_mm=100, height_mm=85,
        layouts=(PageLayout('sheet', 'Sheet', frames),), loop_pages=('sheet',),
        fields=(NamedField('title', 'Title'), NamedField('amount', 'Amount', True, 'number'),
                NamedField('date', 'Date', True, 'date')))
    source = (':::field title\r\n甲乙\r\n:::\r\n'
              ':::field amount\r\n12\r\n:::\r\n'
              f':::field date\r\n{scoped("right", "2026-12-10").replace(chr(10), chr(13)+chr(10))}\r\n:::\r\n丙')
    session = SourceSession(source)
    for char, mode in (('甲', 'center'), ('12', 'right')):
        pos = session.source.index(char, session.source.index(':::field amount') if char == '12' else 0)
        selected = paragraph_selection(session.source, source_blocks(session.source, fields=True), pos, pos)
        apply_alignment(session, selected, mode)
    with pytest.raises(ValueError):
        paragraph_selection(session.source, source_blocks(session.source, fields=True),
                            session.source.index('甲'), session.source.index('12'))
    result = layout_markdown(parse_markdown(session, field_blocks=True),
                             AssetResolver(generated=provider('甲乙丙'), builtin_numbers=True),
                             flow=FlowStyle(template=template))
    assert not any(d.code.startswith(('paragraph-align-', 'template-field-type')) for d in result.diagnostics)
    han = [f for f in result.fragments if f.text in '甲乙']
    assert (han[0].logical_bounds[0] + han[-1].logical_bounds[2]) / 2 == pytest.approx(50)
    two, = (f for f in result.fragments if f.text == '2' and f.span.start == session.source.index('12', session.source.index(':::field amount')) + 1)
    assert two.logical_bounds[2] == pytest.approx(30)
    assert session.undo() and session.undo() and session.source == source


def test_unpaired_alignment_cannot_cross_a_field_boundary():
    source = ':::field title\n' + r'\begin{paragraphalign}{right}' + '\n甲\n:::\n乙\n' + r'\end{paragraphalign}'
    document = parse_markdown(source, field_blocks=True)
    assert {d.code for d in document.diagnostics} >= {
        'paragraph-align-missing-end', 'paragraph-align-unexpected-end'}
    assert [dict(n.attributes).get('paragraph_align') for top in document.nodes for n in top.walk()
            if n.kind == 'paragraph'] == [None, None]
