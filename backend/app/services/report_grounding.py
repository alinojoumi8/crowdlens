"""Bounded original-source and executed-trace context for report generation.

These mechanical quotation/probability checks are not factual certification.
"""
import re
from .claim_ledger import SCOPE_KEYS, canonical_digest, validate_source
from .source_retrieval import freeze_sources
from .source_scope import resolve_source_scope
from .simulation_activity import read_activity, unique_actions, summarize_activity
from .legal_authorities import admitted_sources
from .report_semantics import REF

CONTRACT = 'report-grounding-v1'
_QUOTATION = re.compile(r'^ {0,3}>[ \t]*(?P<block>[^\r\n]+)|["“](?P<inline>[^"”\r\n]+)["”]', re.M)
_QUOTATION_CITATION = re.compile(r'\[(?:doc_[A-Za-z0-9_-]+(?:,[^\]\r\n]+)?|' + REF + r')\]')


def select_report_sources(rows, config, maximum=60000):
    """Keep document openings and explicit procedural anchors within the same cap."""
    def position(row):
        index = (row.get('locator') or {}).get('chunk_index')
        return index if type(index) is int and index >= 0 else float('inf')
    ordered = sorted(rows, key=lambda r: (r['document_id'], position(r), r['evidence_id']))
    first = {}
    for row in ordered:
        first.setdefault(row['document_id'], row['evidence_id'])
    legal = config.get('report_mode') == 'legal_case' or (config.get('prediction_settings') or {}).get('report_mode') == 'legal_case'
    def priority(row):
        text = row['excerpt']
        opening = first[row['document_id']] == row['evidence_id']
        anchor = legal and (bool(re.search(r'THE MOTION IS FOR', text, re.I))
            or bool(re.search(r'(?im)^APPROVED HEARING DATE[ \t]*:[ \t]*\S[^\n]+', text))
            or ('THIS COURT' in text and bool(re.search(r'extended to trial|Expanded Scope|amended to expand', text, re.I))))
        return (0 if opening else 1 if anchor else 2, row['document_id'], position(row), row['evidence_id'])
    selected, used = [], 0
    for row in sorted(ordered, key=priority):
        if used + len(row['excerpt']) > maximum:
            continue
        selected.append(row)
        used += len(row['excerpt'])
    return selected


def build_report_grounding(storage, config, graph_id, simulation_dir):
    packet = {'report_contract': CONTRACT, 'graph_id': graph_id, 'status': 'unavailable',
              'original_sources': [], 'limitations': []}
    try:
        scope = resolve_source_scope({'graph_id': graph_id}, config)
        packet.update(scope)
        corpus = freeze_sources(storage.get_source_chunks(**scope), scope)
        # Embeddings are retrieval machinery, not report evidence or prompt data.
        selected = select_report_sources(corpus['sources'], config)
        sources = []
        if len(selected) < len(corpus['sources']):
            packet['limitations'].append('report_source_context_truncated')
        for row in selected:
            sources.append({k: v for k, v in row.items() if k not in ('embedding', 'embedding_provider_id')})
        packet.update(original_sources=sources, source_corpus_digest=corpus['digest'],
                      available_source_count=len(corpus['sources']), selected_source_count=len(sources),
                      status='available' if sources else 'unavailable')
        packet['limitations'].extend(corpus['limitations'])
    except Exception:
        packet['limitations'].append('original_source_scope_or_retrieval_unavailable')
    # Do not manufacture provenance for legacy rows lacking phase labels.
    raw = read_activity(simulation_dir)
    actions, used = [], 0
    all_unique = unique_actions(raw)
    for index, row in enumerate(all_unique):
        reference = f"{row['platform']}:trace:{row['trace_id']}" if row.get('trace_id') is not None else f"{row['platform']}:legacy:{index}"
        item = {**row, 'reference': reference}
        size = len(str(item))
        if len(actions) >= 200 or used + size > 60000:
            packet['limitations'].append('report_action_context_truncated')
            break
        actions.append(item)
        used += size
    if any(row['origin'] == 'unknown' for row in all_unique):
        packet['limitations'].append('legacy_action_origins_unverified')
    activation_mode = (config.get('prediction_settings') or {}).get('activation_mode', 'stochastic')
    if activation_mode == 'smoke_round_robin':
        packet['limitations'].append('deterministic_smoke_activation_not_realistic_activity')
    packet['simulation_activity'] = {'summary': {**summarize_activity(raw), 'activation_mode': activation_mode}, 'actions': actions,
        'contract': 'initial_post and scheduled_event are scenario inputs; only successful runtime model_action records with nonempty authored text establish written responses; unknown is unverified legacy origin; smoke_round_robin deliberately schedules agents for an execution test, not a realistic activity sample'}
    packet['digest'] = canonical_digest(packet)
    return packet


def _verified_revision_spans(text, report, scope):
    """Locate verified revised sections and summary passages inside report prose."""
    if not report or not getattr(report, 'outline', None):
        return [], []
    if any(not isinstance(scope.get(k), str) or not scope[k] for k in SCOPE_KEYS):
        return [], []
    outline = report.outline
    section_spans = []
    search_from = 0
    for section in getattr(outline, 'sections', None) or []:
        ledger = getattr(section, 'claim_ledger', None) or []
        cards = getattr(section, 'evidence_cards', None) or []
        body = getattr(section, 'content', None) or ''
        if not ledger or not cards or not body:
            continue
        cards_by_id = {}
        for card in cards:
            if isinstance(card, dict) and validate_source(card, scope) is None:
                cards_by_id[card['evidence_id']] = card
        if not cards_by_id:
            continue
        citations = list(dict.fromkeys(
            citation for claim in ledger if isinstance(claim, dict)
            for citation in (claim.get('citation_ids') or [])
            if isinstance(citation, str)
        ))
        footnotes = {
            str(index): cards_by_id[eid]
            for index, eid in enumerate(citations, 1)
            if eid in cards_by_id
        }
        if not footnotes:
            continue
        header = f"## {section.title}\n\n"
        anchor = header + body
        pos = text.find(anchor, search_from)
        if pos < 0:
            pos = text.find(anchor)
        if pos < 0:
            continue
        body_start = pos + len(header)
        body_end = body_start + len(body)
        section_spans.append((body_start, body_end, footnotes))
        search_from = body_end

    summary_spans = []
    summary = getattr(outline, 'summary', None)
    passages = (getattr(report, 'revision', None) or {}).get('summary_sources') or []
    if isinstance(summary, str) and summary and isinstance(passages, list):
        title_header = f"# {outline.title}\n\n"
        summary_anchor = title_header + summary
        pos = text.find(summary_anchor)
        if pos >= 0:
            summary_start = pos + len(title_header)
            for passage in passages:
                if not isinstance(passage, dict):
                    continue
                start, end = passage.get('start'), passage.get('end')
                passage_text = passage.get('text')
                passage_sources = passage.get('sources')
                if (type(start) is not int or type(end) is not int
                        or not 0 <= start < end <= len(summary)
                        or summary[start:end] != passage_text
                        or not isinstance(passage_sources, list) or not passage_sources):
                    continue
                valid_sources = [
                    s for s in passage_sources
                    if isinstance(s, dict) and validate_source(s, scope) is None
                ]
                if len(valid_sources) == len(passage_sources):
                    summary_spans.append((summary_start + start, summary_start + end, valid_sources))
    return section_spans, summary_spans


def _footnote_sources_for_paragraph(paragraph, paragraph_start, paragraph_end, section_spans):
    for span_start, span_end, footnotes in section_spans:
        if span_start <= paragraph_start and paragraph_end <= span_end:
            refs = set(re.findall(r'\[([1-9][0-9]*)\]', paragraph))
            return [footnotes[num] for num in refs if num in footnotes], True
    return [], False


def _summary_sources_for_range(start, end, summary_spans):
    matched = []
    for span_start, span_end, span_sources in summary_spans:
        if span_start <= start and end <= span_end:
            matched.extend(span_sources)
    return matched


def provenance_issues(content, grounding, forecast, report=None):
    if grounding.get('report_contract') != CONTRACT:
        return []
    issues = []
    sources = admitted_sources(grounding)
    scope = {k: grounding.get(k) for k in SCOPE_KEYS}
    section_spans, summary_spans = _verified_revision_spans(content, report, scope)
    known_documents = {row.get('document_id') for row in sources}
    for identifier in set(re.findall(r'\[(doc_[A-Za-z0-9_-]+)(?=[,\]])', content)):
        if identifier not in known_documents:
            issues.append({'code': 'unknown_document_citation', 'blocking': True,
                'message': 'Document citation is not an admitted original document ID.', 'document_id': identifier})
    actions = (grounding.get('simulation_activity') or {}).get('actions') or []
    normalize = lambda value: re.sub(r'\s+', ' ', value).strip()
    def _model_action_texts(action_args):
        if not isinstance(action_args, dict):
            return []
        return [
            normalize(action_args[key])
            for key in ('content', 'quote_content', 'comment', 'reply_content', 'text')
            if isinstance(action_args.get(key), str) and action_args.get(key).strip()
        ]
    paragraph_cursor = 0
    for paragraph in re.split(r'\n\s*\n', content):
        paragraph_start = content.find(paragraph, paragraph_cursor)
        paragraph_end = paragraph_start + len(paragraph)
        paragraph_cursor = paragraph_end
        document_citations = set(re.findall(r'\[(doc_[A-Za-z0-9_-]+)(?=[,\]])', paragraph))
        footnote_sources, in_revised_section = _footnote_sources_for_paragraph(
            paragraph, paragraph_start, paragraph_end, section_spans
        )
        for match in _QUOTATION.finditer(paragraph):
            quote = match['inline']
            if quote is None:
                quote = _QUOTATION_CITATION.sub('', match['block']).strip()
                if in_revised_section:
                    quote = re.sub(r'(?:\s*\[[1-9][0-9]*\])+$', '', quote).strip()
                if (quote.startswith('"') and quote.endswith('"')
                        or quote.startswith('“') and quote.endswith('”')):
                    quote = quote[1:-1]
            text = normalize(quote)
            if not text:
                continue
            quote_start = paragraph_start + match.start()
            quote_end = paragraph_start + match.end()
            summary_sources = _summary_sources_for_range(quote_start, quote_end, summary_spans)
            original = any(text in normalize(row.get('excerpt', ''))
                           and row.get('document_id') in document_citations for row in sources)
            if not original and footnote_sources:
                original = any(
                    text in normalize(card.get('window') or card.get('excerpt') or '')
                    for card in footnote_sources
                )
            if not original and summary_sources:
                original = any(
                    text in normalize(card.get('window') or card.get('excerpt') or '')
                    for card in summary_sources
                )
            trace = any(row.get('origin') == 'model_action'
                        and f"[{row.get('reference', '')}]" in paragraph
                        and any(text in candidate for candidate in _model_action_texts(row.get('action_args')))
                        for row in actions)
            if not original and not trace:
                issues.append({'code': 'unverified_quotation', 'blocking': True,
                    'message': 'Quotation is not an exact referenced original-source span or recorded model response.',
                    'quote': quote[:300], 'draft_span': match.group(),
                    'draft_start': quote_start,
                    'draft_end': quote_end})
    if forecast.get('reason') == 'evidence_only':
        for table in re.findall(r'(?:^\|.*\n?)+', content, re.M):
            if (re.search(r'probabilit|likelihood|chance of|confidence', table.splitlines()[0], re.I)
                    and re.search(r'\|\s*(?:0?\.\d+|\d+(?:\.\d+)?\s*%)\s*\|', table)):
                issues.append({'code': 'evidence_only_probability_table', 'blocking': True,
                    'message': 'Evidence-only reports cannot publish numerical outcome probability tables.'})
    # Generated sections must not issue a second numerical forecast. Remove
    # only the exact deterministic authority block. Other percentages need an
    # original-document reference and a matching recorded source number.
    from .forecasting import forecast_to_markdown
    body = content.replace(forecast_to_markdown(forecast), '', 1)
    body_section_spans, body_summary_spans = _verified_revision_spans(body, report, scope)
    body_cursor = 0
    for paragraph in re.split(r'\n\s*\n', body):
        paragraph_start = body.find(paragraph, body_cursor)
        paragraph_end = paragraph_start + len(paragraph)
        body_cursor = paragraph_end
        document_citations = set(re.findall(r'\[(doc_[A-Za-z0-9_-]+)(?=[,\]])', paragraph))
        footnote_sources, _ = _footnote_sources_for_paragraph(
            paragraph, paragraph_start, paragraph_end, body_section_spans
        )
        for pct_match in re.finditer(r'(\d+(?:\.\d+)?)\s*%', paragraph):
            number = pct_match.group(1)
            pct_start = paragraph_start + pct_match.start()
            pct_end = paragraph_start + pct_match.end()
            summary_sources = _summary_sources_for_range(pct_start, pct_end, body_summary_spans)
            sourced = any(row.get('document_id') in document_citations
                and any(float(value) == float(number) for value in re.findall(r'(\d+(?:\.\d+)?)\s*%', row.get('excerpt', '')))
                for row in sources)
            if not sourced and footnote_sources:
                sourced = any(
                    any(float(value) == float(number)
                        for value in re.findall(r'(\d+(?:\.\d+)?)\s*%', card.get('window') or card.get('excerpt') or ''))
                    for card in footnote_sources
                )
            if not sourced and summary_sources:
                sourced = any(
                    any(float(value) == float(number)
                        for value in re.findall(r'(\d+(?:\.\d+)?)\s*%', card.get('window') or card.get('excerpt') or ''))
                    for card in summary_sources
                )
            if not sourced:
                sourced = any(
                    row.get('origin') == 'model_action'
                    and row.get('reference')
                    and f"[{row['reference']}]" in paragraph
                    and any(
                        float(value) == float(number)
                        for value in re.findall(
                            r'(\d+(?:\.\d+)?)\s*%',
                            str((row.get('action_args') or {}).get('content', '')),
                        )
                    )
                    for row in actions
                )
            if not sourced:
                issues.append({'code': 'forecast_probability_mismatch', 'blocking': True,
                    'message': 'Numerical percentages outside the frozen forecast table require an original-source reference and matching source number.',
                    'received_percent': number})
    if grounding.get('status') != 'available' or grounding.get('limitations'):
        issues.append({'code': 'report_provenance_limited', 'blocking': False, 'requires_review': True,
            'message': 'Original-source or executed-action context is unavailable or bounded; inspect saved provenance and limitations.'})
    return issues
