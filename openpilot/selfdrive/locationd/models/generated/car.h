#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_err_fun(double *nom_x, double *delta_x, double *out_1295744778515267649);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_1460908610753608115);
void car_H_mod_fun(double *state, double *out_6499818557924566390);
void car_f_fun(double *state, double dt, double *out_6543708270342745042);
void car_F_fun(double *state, double dt, double *out_2170867416543958454);
void car_h_25(double *state, double *unused, double *out_8114969045406334770);
void car_H_25(double *state, double *unused, double *out_7043233690600320386);
void car_h_24(double *state, double *unused, double *out_272273663433472400);
void car_H_24(double *state, double *unused, double *out_4866019266993170413);
void car_h_30(double *state, double *unused, double *out_6694325500049194496);
void car_H_30(double *state, double *unused, double *out_4524900732093071759);
void car_h_26(double *state, double *unused, double *out_6750745305999511475);
void car_H_26(double *state, double *unused, double *out_7662007064235175006);
void car_h_27(double *state, double *unused, double *out_679825610977633957);
void car_H_27(double *state, double *unused, double *out_2301306660909128542);
void car_h_29(double *state, double *unused, double *out_6091009615372716979);
void car_H_29(double *state, double *unused, double *out_4014669387778679575);
void car_h_28(double *state, double *unused, double *out_8970608998465920519);
void car_H_28(double *state, double *unused, double *out_9097068404848210149);
void car_h_31(double *state, double *unused, double *out_2871216264054328521);
void car_H_31(double *state, double *unused, double *out_7035798962001823530);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}