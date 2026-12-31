import { provideZonelessChangeDetection } from '@angular/core';
import { bootstrapApplication } from '@angular/platform-browser';
import { PhoneComponent } from './phone.component';

bootstrapApplication(PhoneComponent, { providers: [provideZonelessChangeDetection()] })
  .catch(() => console.error('The phone page could not start.'));
