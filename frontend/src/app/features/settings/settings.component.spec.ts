import { TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientService } from '../../core/api/api-client.service';
import { SettingsComponent } from './settings.component';

describe('SettingsComponent', () => {
  it('renders settings tabs and loads environment info', async () => {
    const getEnvironmentInfo = vi.fn().mockResolvedValue(null);
    await TestBed.configureTestingModule({
      imports: [SettingsComponent],
      providers: [
        {
          provide: ApiClientService,
          useValue: {
            getEnvironmentInfo,
            getSystemStatus: vi.fn().mockResolvedValue({}),
            getVoiceStatus: vi.fn().mockResolvedValue({ enabled: false }),
            request: vi.fn().mockResolvedValue([]),
          },
        },
      ],
    }).compileComponents();

    const fixture = TestBed.createComponent(SettingsComponent);
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.querySelector('.ai-tabs')).not.toBeNull();
    expect(el.querySelectorAll('.ai-tabs__btn').length).toBe(4);
    expect(getEnvironmentInfo).toHaveBeenCalledTimes(1);
  });
});
