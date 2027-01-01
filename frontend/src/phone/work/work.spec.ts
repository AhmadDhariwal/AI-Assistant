import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { ApprovalComponent, Review } from './approval.component';
import { CodingProposalComponent } from './coding-proposal.component';
import { ProgressComponent } from './progress.component';
import { ResearchApprovalComponent } from './research-approval.component';
import { TaskStartComponent } from './task-start.component';
import { WorkflowStepsComponent } from './workflow-steps.component';

const untrusted = '<img src=x onerror="alert(1)"><script>run()</script>';
async function review(extra = {}): Promise<Review> {
  const head = {task_id: 'a', approval_id: 'b', status: 'PENDING', version: 1,
    fingerprint: 'a'.repeat(64), expires_at: new Date(Date.now() + 60000).toISOString()};
  const value = JSON.stringify({...head, workspace: 'a'.repeat(64), destination: 'b'.repeat(64), action: untrusted,
    step_id: 'step', risk: 'R3', tool_version: '1', reviewed_args: {path:'readme.txt',
      scope: {boundary:'workspace',root_identity:'a'.repeat(64),target_identity:'b'.repeat(64)}}, files: [],
    diff: '', spend_cap_micro_usd: 0, ...extra});
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value));
  return {...head, review: value, review_digest: Array.from(new Uint8Array(digest),
    b => b.toString(16).padStart(2, '0')).join('')};
}

describe('Offline work', () => {
  it('shows the entire review as text and binds a single explicit decision', async () => {
    const f = TestBed.createComponent(ApprovalComponent);
    const item = await review();
    f.componentRef.setInput('item', item);
    const sent = vi.fn();
    f.componentInstance.decision.subscribe(sent);
    f.detectChanges();
    const buttons = () => f.nativeElement.querySelectorAll('button');
    expect(buttons()[0].textContent.trim()).toBe('Reject');
    expect(buttons()[1].disabled).toBe(true);
    await vi.waitFor(() => { f.detectChanges(); expect(f.nativeElement.querySelector('input')).toBeTruthy(); });
    expect(f.nativeElement.querySelector('pre').textContent).toBe(item.review);
    expect(f.nativeElement.querySelector('img,script')).toBeNull();
    expect(buttons()[1].disabled).toBe(true);
    f.nativeElement.querySelector('input').click();
    f.detectChanges();
    expect(buttons()[1].type).toBe('button');
    buttons()[1].click();
    buttons()[1].click();
    expect(sent).toHaveBeenCalledTimes(1);
    expect(sent).toHaveBeenCalledWith({task_id:'a', approval_id:'b', decision:'approve',
      fingerprint:item.fingerprint, expected_version:1, review_digest:item.review_digest});
  });

  it('blocks missing, changed, expired, truncated and laptop-only approvals', async () => {
    const f = TestBed.createComponent(ApprovalComponent);
    const item = await review();
    const sent = vi.fn();
    f.componentInstance.decision.subscribe(sent);
    for (const changed of [{...item, review: item.review!.slice(0, -1)}, {...item, version:2},
      {...item, review_digest:'0'.repeat(64)}, {...item, laptop_only:true},
      {...item, expires_at:'2000-01-01T00:00:00Z'}, await review({destination:''}),
      await review({truncated:true}), await review({reviewed_args:{scope:{}}}),
      await review({risk:undefined}), await review({stage:'isolated_execution', context_files:[{}]}), {...item, review: undefined}]) {
      f.componentRef.setInput('item', changed);
      f.detectChanges();
      await new Promise(resolve => setTimeout(resolve, 5));
      f.detectChanges();
      expect(f.nativeElement.querySelector('input')).toBeNull();
      expect(f.nativeElement.querySelectorAll('button')[1].disabled).toBe(true);
    }
    f.nativeElement.querySelector('button').click();
    expect(sent).toHaveBeenCalledWith({task_id:'a', approval_id:'b', expected_version:1, decision:'reject'});
  });

  it('shows a complete coding snapshot and invalidates review when limits disappear', async () => {
    const f = TestBed.createComponent(ApprovalComponent);
    const code = {stage:'isolated_execution', risk_tier:'R3', agent_id:'codex', workspace_id:'12345678',
      workspace:'demo', workspace_name:'demo', model:'test', destination:'test', simulated_provider:true,
      files:['a.py'], verification_profile:'pytest', context_tokens:123, spend_cap_micro_usd:50000,
      goal_sha256:'a'.repeat(64), context_sha256:'b'.repeat(64), context_files:[
        {path:'a.py',role:'editable',included:true,reason:'',size_bytes:20,sha256:'c'.repeat(64)}],
      max_requests:3, max_input_tokens:200, max_output_tokens:200, timeout_seconds:60,
      max_actual_input_tokens:600, max_admitted_input_tokens:600, max_total_output_tokens:600,
      max_spend_cap_micro_usd:50000, worst_case_run_micro_usd:49999, allow_retries:false,
      allow_fallback:false, allow_auto_apply:false, allow_git_mutations:false};
    f.componentRef.setInput('item',await review(code));
    f.detectChanges();
    await vi.waitFor(() => { f.detectChanges(); expect(f.nativeElement.querySelector('input')).toBeTruthy(); });
    const pre = f.nativeElement.querySelector('pre');
    Object.defineProperties(pre, {scrollHeight:{value:600},clientHeight:{value:100}});
    pre.dispatchEvent(new Event('scroll'));
    f.detectChanges();
    expect(f.nativeElement.querySelector('input').disabled).toBe(true);
    pre.scrollTop=500;
    pre.dispatchEvent(new Event('scroll'));
    f.detectChanges();
    f.nativeElement.querySelector('input').click();
    f.detectChanges();
    expect(f.nativeElement.querySelectorAll('button')[1].disabled).toBe(false);
    f.componentRef.setInput('item',await review({...code, max_requests:undefined}));
    f.detectChanges();
    await new Promise(resolve => setTimeout(resolve,5));
    f.detectChanges();
    expect(f.nativeElement.querySelector('input')).toBeNull();
    expect(f.nativeElement.querySelectorAll('button')[1].disabled).toBe(true);
  });

  it('renders a large read-only diff at 360px without injecting markup', () => {
    const f = TestBed.createComponent(ApprovalComponent);
    f.nativeElement.style.width = '360px';
    const diff = untrusted.repeat(4000);
    f.componentRef.setInput('changes', [{path:'a',kind:'modify',unified_diff:diff}]);
    f.detectChanges();
    expect(f.nativeElement.querySelector('pre').textContent).toBe(diff);
    expect(f.nativeElement.querySelector('img,script')).toBeNull();
    expect(f.nativeElement.textContent).not.toContain('Approve');
    f.nativeElement.querySelector('button').click();
    f.detectChanges();
    expect(f.nativeElement.querySelector('pre').classList.contains('lines')).toBe(true);
  });

  it('requires a new review after destinations change', () => {
    const f = TestBed.createComponent(ResearchApprovalComponent);
    const query = {query:untrusted, allowed_domains:[], allowed_origins:['https://example.org'],
      expected_revision:1, max_search_results:3, max_pages_to_fetch:1, max_https_requests:2};
    f.componentRef.setInput('request',query);
    f.componentRef.setInput('maxCredits',1);
    f.detectChanges();
    const approve = () => f.nativeElement.querySelectorAll('button')[1];
    expect(approve().disabled).toBe(true);
    expect(f.nativeElement.querySelector('img,script')).toBeNull();
    f.nativeElement.querySelector('input').click();
    f.detectChanges();
    expect(approve().disabled).toBe(false);
    f.componentRef.setInput('request',{...query,allowed_origins:['javascript:alert(1)']});
    f.detectChanges();
    expect(approve().disabled).toBe(true);
  });

  it('runs only an explicitly reviewed matching research grant', () => {
    const f = TestBed.createComponent(ResearchApprovalComponent);
    const sent = vi.fn();
    f.componentInstance.run.subscribe(sent);
    const request = {query:'docs', allowed_domains:[], allowed_origins:['https://example.org'],
      expected_revision:1, max_search_results:3, max_pages_to_fetch:1, max_https_requests:2};
    const grant = {...request, max_search_requests:1, max_search_credits:1, provider_id:'tavily',
      monetary_micro_usd:0, context_selection:'Query only', binding_digest:'a'.repeat(64),
      approval_ref:'00000000-0000-0000-0000-000000000001', expires_at:new Date(Date.now()+60000).toISOString()};
    f.componentRef.setInput('request',request);
    f.componentRef.setInput('maxCredits',1);
    for (const altered of [{query:'changed'}, {allowed_origins:[]}, {max_search_results:4},
      {max_search_credits:2}, {binding_digest:undefined}, {expires_at:'2000-01-01T00:00:00Z'}]) {
      f.componentRef.setInput('grant',{...grant,...altered});
      f.detectChanges();
      expect(f.nativeElement.querySelector('input')).toBeNull();
      f.componentInstance.approve();
      expect(sent).not.toHaveBeenCalled();
    }
    f.componentRef.setInput('grant',grant);
    f.detectChanges();
    expect(f.nativeElement.textContent).toContain(grant.binding_digest);
    expect(f.nativeElement.textContent).toContain(grant.expires_at);
    f.nativeElement.querySelector('input').click();
    f.detectChanges();
    f.nativeElement.querySelectorAll('button')[1].click();
    expect(sent).toHaveBeenCalledWith(expect.objectContaining({binding_digest:grant.binding_digest,
      approval_ref:grant.approval_ref,query:request.query}));
    expect(sent.mock.calls[0][0]).not.toHaveProperty('max_https_requests');
  });

  it('keeps proposal and task creation separate from execution', () => {
    const f = TestBed.createComponent(TaskStartComponent);
    const sent = vi.fn();
    f.componentInstance.start.subscribe(sent);
    f.detectChanges();
    expect(f.nativeElement.querySelector('button').disabled).toBe(true);
    f.componentInstance.draft.set('Review');
    f.detectChanges();
    f.nativeElement.querySelector('button').click();
    expect(sent).toHaveBeenCalledWith({instruction:'Review', routing_profile:'offline'});
    const p = TestBed.createComponent(CodingProposalComponent);
    p.componentRef.setInput('workspace','test');
    p.componentRef.setInput('proposal',{workspace_id:'a',agent_id:'codex',target_paths:['x'],
      verification_profile:'pytest',requested_spend_cap_micro_usd:50000});
    p.detectChanges();
    expect(p.nativeElement.querySelector('button').disabled).toBe(true);
    expect(p.nativeElement.textContent).not.toContain('Approve');
  });

  it('keeps events and workflow text inert', () => {
    const f = TestBed.createComponent(ProgressComponent);
    f.componentRef.setInput('task',{status:'running',events:[{message:untrusted,stage:'working'}]});
    f.detectChanges();
    const p = TestBed.createComponent(WorkflowStepsComponent);
    p.componentRef.setInput('plan',{status:'waiting',objective:untrusted,steps:[]});
    p.detectChanges();
    for (const el of [f.nativeElement,p.nativeElement]) {
      expect(el.querySelector('script,img')).toBeNull();
      expect(el.textContent).toContain(untrusted);
    }
  });
});
