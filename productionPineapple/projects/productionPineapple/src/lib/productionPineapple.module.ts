import { NgModule } from '@angular/core';
import { CommonModule } from '@angular/common';
import { RouterModule, Routes } from '@angular/router';
import { FlexLayoutModule } from '@angular/flex-layout';
import { FormsModule } from '@angular/forms';

import { MaterialModule } from './modules/material/material.module';
import { productionPineappleComponent } from './components/productionPineapple.component';

const routes: Routes = [
    { path: '', component: productionPineappleComponent }
];

@NgModule({
    declarations: [productionPineappleComponent],
    imports: [
        RouterModule.forChild(routes),
        MaterialModule,
        CommonModule,
        FormsModule,
        FlexLayoutModule,
    ],
    exports: [productionPineappleComponent],
})
export class productionPineappleModule { }
