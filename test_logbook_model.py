import unittest
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from logbook_model import (qualify_claims,extract,prepare_evidence,evidence_batches,
                           compact_json,MAX_EVIDENCE_CHARS)
from logbook_client import post
from logbook_client import password_for


PATH='\\TOP.TEST:FREQUENCY'
RULES={PATH:dict(kind='setpoint',aliases=['test frequency'],storage_unit='Hz',
                 units={'MHz':1e6,'Hz':1},minimum=0,maximum=1e9)}
NODES=[dict(path=PATH,donor_value=dict(dtype=52))]


class ClaimTests(unittest.TestCase):
    def context(self,text,shot=5):
        return dict(entries=[dict(dbkey=1,guid='source-guid',entered='date',shot=shot,text=text,voided=None)])

    def claim(self,quote,value=80):
        return dict(path=PATH,dbkey=1,quote=quote,value=value,units='MHz',applies_to_shot=5,nature='observed_setting')

    def test_cited_observation_and_units_conversion(self):
        quote='Test frequency was 80 MHz for this shot.'
        accepted,review=qualify_claims([self.claim(quote)],self.context(quote),RULES,5,NODES)
        self.assertEqual(accepted[PATH]['value'],80e6)
        self.assertTrue(review[0]['accepted'])

    def test_plans_wrong_shot_quotes_units_and_hallucinations_rejected(self):
        for text,quote,value,shot in [
            ('Next shot: test frequency 80 MHz.','test frequency 80 MHz.',80,5),
            ('Test frequency was 80 MHz.','Test frequency was 80 MHz.',80,4),
            ('Test frequency was 80 MHz.','Test frequency was 81 MHz.',81,5),
            ('Test frequency was 80 MHz.','Test frequency was 80 MHz.',81,5),
            ('Test frequency was 80 Hz.','Test frequency was 80 Hz.',80,5)]:
            accepted,review=qualify_claims([self.claim(quote,value)],self.context(text,shot),RULES,5,NODES)
            self.assertEqual(accepted,{})
            self.assertFalse(review[0]['accepted'])

    def test_conflicting_observations_withheld(self):
        a='Test frequency was 80 MHz.';b='Test frequency was 81 MHz.'
        context=self.context(a);context['entries'].append(dict(context['entries'][0],dbkey=2,text=b))
        second=dict(self.claim(b,81),dbkey=2)
        accepted,review=qualify_claims([self.claim(a),second],context,RULES,5,NODES)
        self.assertEqual(accepted,{})
        self.assertTrue(all(not r['accepted'] for r in review))

    def test_llm_requires_local_endpoint_and_explicit_rules(self):
        for endpoint,model,rules in [('https://example.com','qwen3:32b',RULES),
                                     ('http://127.0.0.1:11434','model:cloud',RULES),
                                     ('http://127.0.0.1:11434','qwen3:32b',{})]:
            with self.assertRaises(ValueError):extract(self.context(''),rules,5,NODES,model,endpoint)


def entry(key,shot,text,topic='TEST'):
    return dict(dbkey=key,guid=f'entry-{key}',run=1,shot=shot,text=text,topic=topic,
                entered='2000-06-16T10:00:00',voided=None)


def reply(claims=None,**extra):
    return BytesIO(json.dumps(dict(model='qwen3:32b',done_reason='stop',
        total_duration=1000000,prompt_eval_count=100,eval_count=8,
        message=dict(content=json.dumps(dict(claims=claims or []))),**extra)).encode())


class CompactPromptTests(unittest.TestCase):
    def test_rules_compact_without_mutating_originals(self):
        rules={PATH:dict(RULES[PATH],aliases=[PATH,'\\T::TOP.TEST:FREQUENCY','test frequency'],
                         description='Configured test clock, not the RF carrier',evidence='source-id'),
               '\\TOP.TEST:READBACK':dict(RULES[PATH],units={},review_only=True)}
        before=json.dumps(rules,sort_keys=True)
        decisions=NODES+[dict(path='\\TOP.TEST:READBACK')]
        context=dict(entries=[entry(1,5,'Test frequency was 80 MHz.')])
        evidence,active,_,stats=prepare_evidence(context,rules,5,decisions)
        self.assertEqual(list(active),[PATH])
        self.assertEqual(evidence['nodes'][PATH]['aliases'],['test frequency'])
        self.assertEqual(set(evidence['nodes'][PATH]),{'kind','aliases','meaning'})
        self.assertEqual(stats['omitted_rules'],1)
        self.assertEqual(json.dumps(rules,sort_keys=True),before)

    def test_complete_target_and_donor_notes_and_scoped_run_context(self):
        target='Completely unrelated prose\r\nNext shot: test frequency 90 MHz.'
        rows=[entry(1,5,target,'RF'),entry(2,4,'Repeat with no changes.','RF'),
              entry(3,None,'Test diagnostic was calibrated this morning.','TEST'),
              entry(4,None,'Water chiller repairs for another instrument.','PCI'),
              dict(entry(5,5,'Test frequency was 70 MHz.'),voided='date')]
        original=json.dumps(rows,sort_keys=True)
        context=dict(context_shots=[4,5],entries=rows)
        evidence,_,_,stats=prepare_evidence(context,RULES,5,NODES)
        selected={row['dbkey']:row for row in evidence['entries']}
        self.assertEqual(set(selected),{1,2,3})
        self.assertEqual(selected[1]['excerpts'],[dict(start=0,end=len(target),text=target)])
        self.assertEqual(selected[2]['scope'],'donor')
        self.assertEqual(selected[3]['guid'],'entry-3')
        self.assertEqual({r['dbkey'] for r in stats['omitted']},{4,5})
        self.assertEqual(json.dumps(rows,sort_keys=True),original)

    def test_daq_excerpts_preserve_exact_citations(self):
        text=('2 errors occurred\r\n\\CMOD::TOP.OTHER:STORE_ACTION\r\nother failure\r\n'
              '\\CMOD::TOP.TEST:INIT_ACTION\r\n%TEST-ERROR, failure\r\n')
        context=dict(context_shots=[4,5],entries=[entry(1,4,text,'DAQ_ERRORS')])
        evidence,_,_,_=prepare_evidence(context,RULES,5,NODES)
        row=evidence['entries'][0]
        self.assertEqual(row['dbkey'],1)
        self.assertNotIn('OTHER',str(row['excerpts']))
        self.assertIn('%TEST-ERROR',str(row['excerpts']))
        for part in row['excerpts']:self.assertEqual(text[part['start']:part['end']],part['text'])

    def test_long_summary_keeps_selected_sections_and_diagnostic_context(self):
        text=('Run summary for 1000616\n\nTest diagnostic calibration was checked.\n\n'
              'Shot 03 -- Old state.\n\nNext shot: unrelated.\n\n'
              'Shot 04 -- Selected donor.\n\nNext shot: test frequency 80 MHz.\n\n'
              'Shot 05 -- Target conditions.\n\nNext shot: repeat.\n\n'
              'Shot 09 -- Other conditions.\n\n'+('Unrelated later-shot details. '*200))
        context=dict(context_shots=[1000616004,1000616005],entries=[entry(1,None,text,'PO_SUMMARY')])
        evidence,_,_,_=prepare_evidence(context,RULES,1000616005,NODES)
        shown='\n'.join(p['text'] for p in evidence['entries'][0]['excerpts'])
        self.assertIn('Selected donor',shown);self.assertIn('Target conditions',shown)
        self.assertIn('calibration was checked',shown)
        self.assertIn('Next shot: test frequency 80 MHz',shown)
        self.assertNotIn('Old state',shown);self.assertNotIn('Other conditions',shown)
        for part in evidence['entries'][0]['excerpts']:self.assertEqual(text[part['start']:part['end']],part['text'])

    def test_large_target_note_batched_without_losing_source_characters(self):
        text='Test diagnostic: '+('x'*12000)+' test frequency was 80 MHz.'
        context=dict(entries=[entry(1,5,text)])
        evidence,_,_,_=prepare_evidence(context,RULES,5,NODES)
        batches=evidence_batches(evidence,limit=2400)
        self.assertGreater(len(batches),1)
        covered=[False]*len(text)
        for batch in batches:
            self.assertLessEqual(len(compact_json(batch)),2400)
            for row in batch['entries']:
                for part in row['excerpts']:
                    self.assertEqual(text[part['start']:part['end']],part['text'])
                    covered[part['start']:part['end']]=[True]*(part['end']-part['start'])
        self.assertTrue(all(covered))

    def test_extraction_uses_one_schema_and_preserves_qualified_claim(self):
        quote='Test frequency was 80 MHz for this shot.'
        context=dict(entries=[entry(1,5,quote)])
        claim=dict(path=PATH,dbkey=1,quote=quote,value=80,units='MHz',applies_to_shot=5,nature='observed_setting')
        calls=[]
        def model(request,timeout):
            payload=json.loads(request.data);calls.append(payload)
            self.assertNotIn('"properties"',payload['messages'][0]['content'])
            self.assertEqual(payload['format']['properties']['claims']['items']['properties']['path']['enum'],[PATH])
            shown=json.loads(payload['messages'][1]['content'])
            self.assertEqual(shown['entries'][0]['excerpts'][0]['text'],quote)
            return reply([claim])
        with patch('logbook_model.urlopen',side_effect=model):
            accepted,review=extract(context,RULES,5,NODES,'qwen3:32b','http://127.0.0.1:11434')
        self.assertEqual(accepted[PATH]['value'],80e6)
        self.assertEqual(len(calls),1)
        self.assertEqual(review['prompt_stats']['model_calls'],1)
        self.assertEqual(review['usage_summary']['prompt_eval_count'],100)
        self.assertEqual(review['raw_response']['model'],'qwen3:32b')

    def test_quote_not_shown_cannot_qualify(self):
        quote='Test frequency was 80 MHz.'
        context=dict(entries=[entry(1,5,'Other text.\n'+quote)])
        claim=dict(path=PATH,dbkey=1,quote=quote,value=80,units='MHz',applies_to_shot=5,nature='observed_setting')
        accepted,review=qualify_claims([claim],context,RULES,5,NODES,{1:['Other text.']})
        self.assertFalse(accepted)
        self.assertIn('supplied source excerpt',review[0]['reason'])

    def test_conflicts_across_batches_are_withheld(self):
        quotes={1:'Test frequency was 80 MHz.',2:'Test frequency was 81 MHz.'}
        context=dict(entries=[entry(key,5,quote+' '+('more source text '*200)) for key,quote in quotes.items()])
        original=evidence_batches;seen=set();calls=[]
        def model(request,timeout):
            payload=json.loads(request.data);batch=json.loads(payload['messages'][1]['content']);calls.append(batch)
            claims=[]
            for row in batch['entries']:
                key=row['dbkey']
                if key not in seen and any(quotes[key] in p['text'] for p in row['excerpts']):
                    seen.add(key)
                    claims.append(dict(path=PATH,dbkey=key,quote=quotes[key],value=79+key,
                                       units='MHz',applies_to_shot=5,nature='observed_setting'))
            return reply(claims)
        with patch('logbook_model.evidence_batches',side_effect=lambda e:original(e,limit=2400)),patch('logbook_model.urlopen',side_effect=model):
            accepted,review=extract(context,RULES,5,NODES,'qwen3:32b','http://127.0.0.1:11434')
        self.assertGreater(len(calls),1)
        self.assertFalse(accepted)
        self.assertEqual(len(review['claims']),2)
        self.assertTrue(all('Conflicting' in r['reason'] for r in review['claims']))
        self.assertEqual(review['raw_response'],{})
        self.assertEqual(review['usage_summary']['total_duration'],len(calls)*1000000)

    def test_model_cannot_cite_a_quote_from_a_different_batch(self):
        quote='Test frequency was 80 MHz.'
        context=dict(entries=[entry(1,5,('Earlier unrelated source. '*400)+quote)])
        original=evidence_batches;calls=[]
        claim=dict(path=PATH,dbkey=1,quote=quote,value=80,units='MHz',applies_to_shot=5,nature='observed_setting')
        def model(request,timeout):
            batch=json.loads(json.loads(request.data)['messages'][1]['content']);calls.append(batch)
            if len(calls)==1:
                self.assertFalse(any(quote in p['text'] for row in batch['entries'] for p in row['excerpts']))
                return reply([claim])
            return reply()
        with patch('logbook_model.evidence_batches',side_effect=lambda e:original(e,limit=2400)),patch('logbook_model.urlopen',side_effect=model):
            accepted,review=extract(context,RULES,5,NODES,'qwen3:32b','http://127.0.0.1:11434')
        self.assertGreater(len(calls),1)
        self.assertFalse(accepted)
        self.assertIn('supplied source excerpt',review['claims'][0]['reason'])

    def test_review_only_profile_skips_model(self):
        rules={PATH:dict(RULES[PATH],units={},review_only=True)}
        with patch('logbook_model.urlopen') as model:
            accepted,review=extract(dict(entries=[entry(1,5,'Test frequency was 80 MHz.')]),rules,5,NODES,'qwen3:32b','http://127.0.0.1:11434')
        self.assertFalse(accepted);self.assertTrue(review['skipped']);model.assert_not_called()

    def test_length_limited_reply_is_not_silently_accepted(self):
        response=dict(model='qwen3:32b',done_reason='length',message=dict(content='{"claims":[]}'))
        with patch('logbook_model.urlopen',return_value=BytesIO(json.dumps(response).encode())):
            with self.assertRaisesRegex(ValueError,'limit'):
                extract(dict(entries=[entry(1,5,'Test frequency was 80 MHz.')]),RULES,5,NODES,'qwen3:32b','http://127.0.0.1:11434')


class Cursor:
    def __init__(self,db):self.db=db;self.queries=[];self.inserted=False;self.rows=[]
    def execute(self,sql,*parameters):
        self.queries.append((sql,parameters))
        self.rows=[]
        if 'INFORMATION_SCHEMA.COLUMNS' in sql:
            self.rows=[('TOPIC','varchar',32,'NO',None,0),('BRIEF','varchar',80,'YES',None,0)]
        elif sql.startswith('SELECT [TOPIC]'):
            self.rows=[('DATA_REPAIR',)] if self.db.topic else []
        elif sql.startswith('INSERT INTO [dbo].[TOPICS]'):
            self.db.topic=True
        elif sql.startswith('SELECT [DBKEY],[RUN]'):
            self.rows=[(r['dbkey'],r['run'],r['shot'],r['text'],r['voided'])
                       for r in self.db.entries if r['guid']==parameters[0]]
        elif sql.startswith('SELECT [DBKEY],[SHOT]'):
            self.rows=[(r['dbkey'],r['shot'],r['guid']) for r in self.db.entries if r['dbkey']==parameters[0]]
        elif sql.startswith('SELECT [DBKEY],[TOPIC]'):
            self.rows=[(r['dbkey'],r['topic'],r['text']) for r in self.db.entries
                       if r['shot']==parameters[0] and r['voided'] is None]
        elif sql.startswith('UPDATE [dbo].[ENTRIES]'):
            for r in self.db.entries:
                if r['dbkey']==parameters[0] and r['shot']==parameters[1] and r['voided'] is None:r['voided']='now'
        elif sql.startswith('INSERT INTO [dbo].[ENTRIES]'):
            if self.db.fail_insert:raise RuntimeError('Insert failed')
            run,shot,topic,text,guid=parameters
            key=max([122]+[r['dbkey'] for r in self.db.entries])+1
            self.db.entries.append(dict(entry(key,shot,text,topic),run=run,guid=guid))
            self.inserted=True
        elif sql.startswith('SELECT [DBKEY] FROM [dbo].[ENTRIES]'):
            if not self.db.fail_lookup:self.rows=[(r['dbkey'],) for r in self.db.entries if r['guid']==parameters[0]]
        else:raise AssertionError('Unexpected SQL: '+sql)
        return self
    def fetchone(self):return self.rows.pop(0) if self.rows else None
    def fetchall(self):rows=self.rows;self.rows=[];return rows


class Connection:
    def __init__(self,entries=(),topic=True):
        self.entries=[dict(r) for r in entries];self.topic=topic
        self.saved_entries=[dict(r) for r in self.entries];self.saved_topic=topic
        self.c=Cursor(self);self.committed=False;self.commits=0;self.rollbacks=0
        self.fail_insert=False;self.fail_lookup=False
    def cursor(self):return self.c
    def commit(self):
        self.committed=True;self.commits+=1
        self.saved_entries=[dict(r) for r in self.entries];self.saved_topic=self.topic
    def rollback(self):
        self.rollbacks+=1
        self.entries=[dict(r) for r in self.saved_entries];self.topic=self.saved_topic


class PublicationTests(unittest.TestCase):
    def test_missing_topic_is_inserted_before_entry_in_same_commit(self):
        db=Connection(topic=False)
        post(db,1,5,'caveats','guid')
        inserts=[(sql,params) for sql,params in db.c.queries if sql.startswith('INSERT')]
        self.assertEqual(len(inserts),2)
        self.assertIn('[dbo].[TOPICS]',inserts[0][0])
        self.assertEqual(inserts[0][1][0],'DATA_REPAIR')
        self.assertIn('[dbo].[ENTRIES]',inserts[1][0])
        self.assertTrue(any('UPDLOCK,HOLDLOCK' in sql for sql,_ in db.c.queries))
        self.assertTrue(db.committed)

    def test_existing_guid_still_ensures_topic(self):
        db=Connection([dict(entry(123,5,'body'),guid='guid')],topic=False)
        self.assertEqual(post(db,1,5,'body','guid'),123)
        self.assertFalse(db.c.inserted)
        self.assertTrue(any(sql.startswith('INSERT INTO [dbo].[TOPICS]') for sql,_ in db.c.queries))

    def test_unknown_required_topic_column_refuses_writes(self):
        db=Connection(topic=False)
        db.c.fetchall=lambda:[('TOPIC','varchar',32,'NO',None,0),('BRIEF','varchar',80,'YES',None,0),('EXTRA','int',None,'NO',None,0)]
        with self.assertRaisesRegex(ValueError,'unsupported required'):post(db,1,5,'body','guid')
        self.assertFalse(any(sql.startswith('INSERT') for sql,_ in db.c.queries))

    def test_insert_is_parameterized(self):
        db=Connection();text="A quote ' and SQL-like text; never executed"
        self.assertEqual(post(db,1000616,1000616005,text,'guid'),123)
        self.assertTrue(db.committed)
        self.assertTrue(all(sql.split()[0] in ('SELECT','INSERT') for sql,_ in db.c.queries))
        insert,parameters=next((sql,p) for sql,p in db.c.queries if sql.startswith('INSERT'))
        self.assertNotIn(text,insert)
        self.assertIn(text,parameters)

    def test_existing_guid_is_not_inserted_again_or_overwritten(self):
        old=dict(entry(123,5,'body'),guid='guid')
        later=entry(124,5,'A later repair','DATA_REPAIR')
        db=Connection([old,later])
        self.assertEqual(post(db,1,5,'body','guid'),123)
        self.assertFalse(db.c.inserted)
        self.assertEqual(db.entries,[old,later])
        for run,shot,text in [(0,5,'body'),(1,6,'body'),(1,5,'different')]:
            with self.assertRaises(ValueError):post(db,run,shot,text,'guid')

    def test_voids_prior_repair_notes_across_topics_but_preserves_other_notes(self):
        rows=[entry(1,5,'Previous repair','DATA_REPAIR'),
              entry(2,5,'PROPOSED RESTORATION: t shot 5\nOld report','OLD_RECOVERY'),
              dict(entry(3,5,'Already voided','DATA_REPAIR'),voided='old date'),
              entry(4,6,'Other shot','DATA_REPAIR'),entry(5,5,'Acquisition observation','DAQ_ERRORS'),
              entry(6,5,'PROPOSED RESTORATION: u shot 5\nOther tree','DATA_REPAIR'),
              entry(7,None,'Run-wide repair note','DATA_REPAIR')]
        db=Connection(rows)
        self.assertEqual(post(db,1,5,'New report','new-guid',tree='t'),123)
        self.assertEqual([r['voided'] for r in db.entries[:7]],['now','now','old date',None,None,None,None])
        self.assertEqual(db.entries[-1]['topic'],'DATA_REPAIR')
        self.assertIsNone(db.entries[-1]['voided'])
        for original,current in zip(rows,db.entries):
            self.assertEqual({k:v for k,v in original.items() if k!='voided'},
                             {k:v for k,v in current.items() if k!='voided'})
        updates=[(sql,p) for sql,p in db.c.queries if sql.startswith('UPDATE')]
        self.assertEqual([p for _,p in updates],[(1,5),(2,5)])
        self.assertTrue(all('SET [VOIDED]=CURRENT_TIMESTAMP' in sql and '[VOIDED] IS NULL' in sql for sql,_ in updates))
        self.assertFalse(any(sql.startswith('DELETE') for sql,_ in db.c.queries))
        self.assertEqual(db.commits,1)

    def test_legacy_receipt_finds_predecessor_under_any_topic(self):
        old=entry(12,5,'An old-format repair note','OLD_TOPIC')
        db=Connection([old])
        post(db,1,5,'New report','new-guid',tree='t',previous=dict(dbkey=12,guid=old['guid']))
        self.assertEqual(db.entries[0]['voided'],'now')
        self.assertEqual(db.entries[0]['topic'],'OLD_TOPIC')
        self.assertEqual(db.entries[1]['text'],'New report')

    def test_wrong_legacy_receipt_refuses_publication(self):
        for receipt in [dict(dbkey=99,guid='entry-12'),dict(dbkey=12,guid='wrong-guid')]:
            db=Connection([entry(12,5,'Old note','OLD_TOPIC')])
            with self.assertRaisesRegex(ValueError,'receipt'):
                post(db,1,5,'New report','new-guid',tree='t',previous=receipt)
            self.assertEqual(db.entries,db.saved_entries)
            self.assertFalse(db.committed)
        db=Connection([entry(12,6,'Another shot','OLD_TOPIC')])
        with self.assertRaisesRegex(ValueError,'receipt'):
            post(db,1,5,'New report','new-guid',previous=dict(dbkey=12,guid='entry-12'))
        self.assertEqual(db.entries[0]['voided'],None)

    def test_already_voided_predecessor_is_preserved(self):
        old=dict(entry(12,5,'Old note','OLD_TOPIC'),voided='old date')
        db=Connection([old])
        post(db,1,5,'New report','new-guid',previous=dict(dbkey=12,guid=old['guid']))
        self.assertEqual(db.entries[0],old)
        self.assertEqual(len(db.entries),2)

    def test_void_and_topic_creation_roll_back_if_insert_or_receipt_lookup_fails(self):
        old=entry(12,5,'Old repair','DATA_REPAIR')
        for failure in ('fail_insert','fail_lookup'):
            db=Connection([old],topic=False);setattr(db,failure,True)
            with self.assertRaises(RuntimeError):post(db,1,5,'New report','new-guid')
            self.assertEqual(db.entries,[old])
            self.assertFalse(db.topic)
            self.assertFalse(db.committed)
            self.assertEqual(db.rollbacks,1)

    def test_retry_after_success_does_not_duplicate_or_void_the_new_entry(self):
        db=Connection([entry(12,5,'Old repair','DATA_REPAIR')])
        key=post(db,1,5,'New report','new-guid')
        committed=[dict(r) for r in db.entries]
        self.assertEqual(post(db,1,5,'New report','new-guid'),key)
        self.assertEqual(db.entries,committed)
        self.assertEqual(len(db.entries),2)

    def test_retry_of_a_superseded_guid_is_refused(self):
        db=Connection([dict(entry(123,5,'Old body'),guid='guid',voided='already superseded'),
                       entry(124,5,'Current report','DATA_REPAIR')])
        with self.assertRaisesRegex(ValueError,'voided'):post(db,1,5,'Old body','guid')
        self.assertEqual(db.entries,db.saved_entries)
        self.assertFalse(db.committed)


class PasswordFileTests(unittest.TestCase):
    def test_default_readonly_plaintext_file_precedes_legacy_config_and_prompt(self):
        with tempfile.TemporaryDirectory(prefix='nci password test ') as temporary:
            root=Path(temporary);path=root/'.logbookpw';path.write_text('example-file-password\n');path.chmod(0o444)
            with patch('logbook_client.Path.home',return_value=root),patch.dict(os.environ,{'NCI_LOGBOOK_PASSWORD':''}),patch('logbook_client.getpass.getpass') as prompt:
                self.assertEqual(password_for(dict(credentials_file=str(root/'missing-json'))),'example-file-password')
                prompt.assert_not_called()
            self.assertEqual(path.read_text(),'example-file-password\n')
            self.assertEqual(path.stat().st_mode&0o777,0o444)

    def test_empty_or_multiline_file_fails_without_prompt_or_secret_echo(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'pw'
            for contents in ('','secret-one\nsecret-two\n'):
                path.write_text(contents)
                with patch.dict(os.environ,{'NCI_LOGBOOK_PASSWORD':''}),patch('logbook_client.getpass.getpass') as prompt:
                    with self.assertRaises(ValueError) as error:password_for(dict(password_file=str(path)))
                    prompt.assert_not_called()
                    self.assertNotIn('secret-one',str(error.exception))


if __name__=='__main__':unittest.main()
