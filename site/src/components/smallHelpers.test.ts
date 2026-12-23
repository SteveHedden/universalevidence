// Direct tests for small functions that take values and return values.
// No other test named them; they were reached only through whole components.
import {describe,expect,test} from 'vitest';
import {buildQueryPath} from '../api/client';
import type {StudyResult} from '../api/client';
import {mergeStudies} from './expandedStudies';
import {resultText,uniqueResultRows} from './resultFindings';
import type {ResultRow} from './InterventionResults';
import {displayInterval,displayMagnitude,scaleFor,transformValue} from './resultScales';
import type {Scale} from './resultScales';
import {directionCountText} from './resultSummaries';
import {partitionSourceOutcomes} from './sourceOutcomes';

const oddsRatio:Scale={unit:'odds ratio',factor:1,ratio:true};
const relative:Scale={unit:'%',factor:100,ratio:true,relative:true};
const points:Scale={unit:'percentage points',factor:100};
const pressure:Scale={unit:'mmHg',factor:1};

describe('scaleFor',()=>{
 test('knows ratios, proportions, plain units and one spelled-out unit',()=>{
  expect(scaleFor('odds ratio')).toEqual(oddsRatio);
  expect(scaleFor('prevalence ratio')).toEqual(relative);
  expect(scaleFor('proportion')).toEqual(points);
  expect(scaleFor('probability difference')).toEqual(points);
  expect(scaleFor('mmHg')).toEqual(pressure);
  expect(scaleFor('centimeters (cm)')).toEqual({unit:'cm',factor:1});
 });
 test('has no scale for a unit it does not list',()=>{
  expect(scaleFor('kg')).toBeUndefined();
  expect(scaleFor('Odds ratio')).toBeUndefined();
 });
});

describe('transformValue',()=>{
 test('multiplies a plain value and flips its sign when the orientation is reversed',()=>{
  expect(transformValue(0.05,points,1)).toBeCloseTo(5);
  expect(transformValue(0.05,points,-1)).toBeCloseTo(-5);
  expect(transformValue(-3,pressure,1)).toBe(-3);
 });
 test('puts a ratio on a scale where no effect is zero, and reverses it by reciprocal',()=>{
  expect(transformValue(1.25,oddsRatio,1)).toBeCloseTo(0.25);
  expect(transformValue(2,oddsRatio,-1)).toBeCloseTo(-0.5);
  expect(transformValue(1.2,relative,1)).toBeCloseTo(20);
  expect(transformValue(1,oddsRatio,1)).toBe(0);
 });
 test('gives nothing for a value it cannot place',()=>{
  expect(transformValue(Number.NaN,pressure,1)).toBeNull();
  expect(transformValue(1,pressure,0)).toBeNull();
  expect(transformValue(0,oddsRatio,1)).toBeNull();
  expect(transformValue(-1,oddsRatio,1)).toBeNull();
 });
});

describe('displayMagnitude',()=>{
 test('shows a ratio as a ratio again',()=>{
  expect(displayMagnitude(0.25,0.25,oddsRatio)).toBe('1.25 odds ratio');
  expect(displayMagnitude(-0.5,0.25,oddsRatio)).toBe('0.5–1.25 odds ratio');
 });
 test('says higher, lower or difference for one value',()=>{
  expect(displayMagnitude(5,5,points)).toBe('5 percentage points higher');
  expect(displayMagnitude(-1,-1,points)).toBe('1 percentage point lower');
  expect(displayMagnitude(0,0,pressure)).toBe('0 mmHg difference');
  expect(displayMagnitude(20,20,relative)).toBe('20% higher (relative)');
 });
 test('shows a range without a direction, rounded to two places',()=>{
  expect(displayMagnitude(-2,3.456,pressure)).toBe('-2 to 3.46 mmHg (estimate range)');
 });
});

describe('displayInterval',()=>{
 test('covers ratio, all higher, all lower and spanning zero',()=>{
  expect(displayInterval(-0.2,0.5,oddsRatio)).toBe('95% interval: 0.8–1.5 (odds ratio)');
  expect(displayInterval(1,4,pressure)).toBe('95% interval: 1–4 mmHg higher');
  expect(displayInterval(-4,-1,pressure)).toBe('95% interval: 1–4 mmHg lower');
  expect(displayInterval(-2,3,pressure)).toBe('95% interval: -2 to +3 mmHg');
  expect(displayInterval(5,10,relative)).toBe('95% interval: 5–10% higher (relative)');
 });
});

test('directionCountText lists non-zero counts in a fixed order',()=>{
 expect(directionCountText({increase:1,decrease:2,mixed:0,unchanged:3})).toBe('2 decreased · 1 increased · 3 unchanged');
 expect(directionCountText({increase:0,decrease:0,mixed:4,unchanged:0})).toBe('4 mixed');
 expect(directionCountText({increase:0,decrease:0,mixed:0,unchanged:0})).toBe('');
});

describe('resultText',()=>{
 test('passes text and numbers through and names what is missing',()=>{
  expect(resultText('12 months')).toBe('12 months');
  expect(resultText(6)).toBe('6');
  expect(resultText(null)).toBe('Timeframe unavailable');
  expect(resultText('')).toBe('Timeframe unavailable');
  expect(resultText({})).toBe('Timeframe unavailable');
 });
 test('reads a reported time with its reference point, or lists the fields',()=>{
  expect(resultText({reported:'Week 12',reference_point:'after enrolment'})).toBe('Week 12 · after enrolment');
  expect(resultText({reported:'Week 12'})).toBe('Week 12');
  expect(resultText({time_frame:'1 year',detail:{a:1}})).toBe('time frame: 1 year; detail: {"a":1}');
 });
});

describe('uniqueResultRows',()=>{
 const row=(extra:Partial<ResultRow>={}):ResultRow=>({study:'s1',measurement:'m1',value:'1',...extra} as ResultRow);
 test('keeps one copy of rows that are the same in every field',()=>{
  expect(uniqueResultRows([row(),row(),row({measurement:'m2'})])).toEqual({rows:[row(),row({measurement:'m2'})],conflicts:[]});
 });
 test('sets aside every copy when two rows for one measurement differ',()=>{
  const result=uniqueResultRows([row(),row({value:'2'}),row({measurement:'m2'})]);
  expect(result.rows).toEqual([row({measurement:'m2'})]);
  expect(result.conflicts).toEqual([row(),row({value:'2'})]);
 });
 test('sets aside a row already marked as conflicting',()=>{
  const marked=row({measurement_conflict:true} as Partial<ResultRow>);
  expect(uniqueResultRows([marked])).toEqual({rows:[],conflicts:[marked]});
 });
});

describe('partitionSourceOutcomes',()=>{
 test('sorts outcomes by their status and drops exact repeats',()=>{
  const study={
   planned_outcomes:[{name:'a'}],
   outcomes:[
    {name:'a',type:'primary'},
    {name:'b',outcome_status:'REPORTED_RESULT'},
    {name:'b',outcome_status:'REPORTED_RESULT'},
    {name:'c'},
    {name:'a'},
   ],
  } as unknown as StudyResult;
  expect(partitionSourceOutcomes(study)).toEqual({
   planned:[{name:'a'},{name:'a',type:'primary'}],
   reported:[{name:'b',outcome_status:'REPORTED_RESULT'}],
   unspecified:[{name:'c'},{name:'a'}],
  });
 });
 test('gives three empty lists for a study with no outcomes',()=>{
  expect(partitionSourceOutcomes({} as StudyResult)).toEqual({planned:[],reported:[],unspecified:[]});
 });
});

describe('mergeStudies',()=>{
 const study=(extra:Record<string,unknown>)=>({source:'aea',...extra} as unknown as StudyResult);
 test('adds only studies not already present, keeping the first copy',()=>{
  const first=study({study_id:'1',title:'kept'});
  const merged=mergeStudies([first],[study({study_id:'1',title:'dropped'}),study({study_id:'2'})]);
  expect(merged).toEqual([first,study({study_id:'2'})]);
 });
 test('treats one study under two concept pairs as two rows',()=>{
  const a=study({study_id:'1',intervention_concept_uri:'https://example.org/i/a'});
  const b=study({study_id:'1',intervention_concept_uri:'https://example.org/i/b'});
  expect(mergeStudies([a],[b])).toEqual([a,b]);
 });
 test('falls back to the address, then the title, when there is no identifier',()=>{
  const byUrl=study({url:'https://example.org/1'});
  expect(mergeStudies([byUrl],[study({url:'https://example.org/1'}),study({title:'Other'})])).toEqual([byUrl,study({title:'Other'})]);
 });
});

describe('buildQueryPath',()=>{
 test('orders the axes, trims values and leaves out empty ones',()=>{
  expect(buildQueryPath({intervention:' b ',state:'a',outcome:'',country:' KE '})).toBe('/query?state=a&intervention=b&country=KE');
 });
 test('is the bare path when nothing is chosen',()=>{
  expect(buildQueryPath({})).toBe('/query');
 });
});
