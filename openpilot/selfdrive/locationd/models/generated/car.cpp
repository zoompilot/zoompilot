#include "car.h"

namespace {
#define DIM 9
#define EDIM 9
#define MEDIM 9
typedef void (*Hfun)(double *, double *, double *);

double rotational_inertia;

void set_rotational_inertia(double x){ rotational_inertia = x;}

double center_to_front;

void set_center_to_front(double x){ center_to_front = x;}

double center_to_rear;

void set_center_to_rear(double x){ center_to_rear = x;}

double stiffness_front;

void set_stiffness_front(double x){ stiffness_front = x;}

double stiffness_rear;

void set_stiffness_rear(double x){ stiffness_rear = x;}
const static double MAHA_THRESH_25 = 3.8414588206941227;
const static double MAHA_THRESH_24 = 5.991464547107981;
const static double MAHA_THRESH_30 = 3.8414588206941227;
const static double MAHA_THRESH_26 = 3.8414588206941227;
const static double MAHA_THRESH_27 = 3.8414588206941227;
const static double MAHA_THRESH_29 = 3.8414588206941227;
const static double MAHA_THRESH_28 = 3.8414588206941227;
const static double MAHA_THRESH_31 = 3.8414588206941227;

/******************************************************************************
 *                      Code generated with SymPy 1.14.0                      *
 *                                                                            *
 *              See http://www.sympy.org/ for more information.               *
 *                                                                            *
 *                         This file is part of 'ekf'                         *
 ******************************************************************************/
void err_fun(double *nom_x, double *delta_x, double *out_1295744778515267649) {
   out_1295744778515267649[0] = delta_x[0] + nom_x[0];
   out_1295744778515267649[1] = delta_x[1] + nom_x[1];
   out_1295744778515267649[2] = delta_x[2] + nom_x[2];
   out_1295744778515267649[3] = delta_x[3] + nom_x[3];
   out_1295744778515267649[4] = delta_x[4] + nom_x[4];
   out_1295744778515267649[5] = delta_x[5] + nom_x[5];
   out_1295744778515267649[6] = delta_x[6] + nom_x[6];
   out_1295744778515267649[7] = delta_x[7] + nom_x[7];
   out_1295744778515267649[8] = delta_x[8] + nom_x[8];
}
void inv_err_fun(double *nom_x, double *true_x, double *out_1460908610753608115) {
   out_1460908610753608115[0] = -nom_x[0] + true_x[0];
   out_1460908610753608115[1] = -nom_x[1] + true_x[1];
   out_1460908610753608115[2] = -nom_x[2] + true_x[2];
   out_1460908610753608115[3] = -nom_x[3] + true_x[3];
   out_1460908610753608115[4] = -nom_x[4] + true_x[4];
   out_1460908610753608115[5] = -nom_x[5] + true_x[5];
   out_1460908610753608115[6] = -nom_x[6] + true_x[6];
   out_1460908610753608115[7] = -nom_x[7] + true_x[7];
   out_1460908610753608115[8] = -nom_x[8] + true_x[8];
}
void H_mod_fun(double *state, double *out_6499818557924566390) {
   out_6499818557924566390[0] = 1.0;
   out_6499818557924566390[1] = 0.0;
   out_6499818557924566390[2] = 0.0;
   out_6499818557924566390[3] = 0.0;
   out_6499818557924566390[4] = 0.0;
   out_6499818557924566390[5] = 0.0;
   out_6499818557924566390[6] = 0.0;
   out_6499818557924566390[7] = 0.0;
   out_6499818557924566390[8] = 0.0;
   out_6499818557924566390[9] = 0.0;
   out_6499818557924566390[10] = 1.0;
   out_6499818557924566390[11] = 0.0;
   out_6499818557924566390[12] = 0.0;
   out_6499818557924566390[13] = 0.0;
   out_6499818557924566390[14] = 0.0;
   out_6499818557924566390[15] = 0.0;
   out_6499818557924566390[16] = 0.0;
   out_6499818557924566390[17] = 0.0;
   out_6499818557924566390[18] = 0.0;
   out_6499818557924566390[19] = 0.0;
   out_6499818557924566390[20] = 1.0;
   out_6499818557924566390[21] = 0.0;
   out_6499818557924566390[22] = 0.0;
   out_6499818557924566390[23] = 0.0;
   out_6499818557924566390[24] = 0.0;
   out_6499818557924566390[25] = 0.0;
   out_6499818557924566390[26] = 0.0;
   out_6499818557924566390[27] = 0.0;
   out_6499818557924566390[28] = 0.0;
   out_6499818557924566390[29] = 0.0;
   out_6499818557924566390[30] = 1.0;
   out_6499818557924566390[31] = 0.0;
   out_6499818557924566390[32] = 0.0;
   out_6499818557924566390[33] = 0.0;
   out_6499818557924566390[34] = 0.0;
   out_6499818557924566390[35] = 0.0;
   out_6499818557924566390[36] = 0.0;
   out_6499818557924566390[37] = 0.0;
   out_6499818557924566390[38] = 0.0;
   out_6499818557924566390[39] = 0.0;
   out_6499818557924566390[40] = 1.0;
   out_6499818557924566390[41] = 0.0;
   out_6499818557924566390[42] = 0.0;
   out_6499818557924566390[43] = 0.0;
   out_6499818557924566390[44] = 0.0;
   out_6499818557924566390[45] = 0.0;
   out_6499818557924566390[46] = 0.0;
   out_6499818557924566390[47] = 0.0;
   out_6499818557924566390[48] = 0.0;
   out_6499818557924566390[49] = 0.0;
   out_6499818557924566390[50] = 1.0;
   out_6499818557924566390[51] = 0.0;
   out_6499818557924566390[52] = 0.0;
   out_6499818557924566390[53] = 0.0;
   out_6499818557924566390[54] = 0.0;
   out_6499818557924566390[55] = 0.0;
   out_6499818557924566390[56] = 0.0;
   out_6499818557924566390[57] = 0.0;
   out_6499818557924566390[58] = 0.0;
   out_6499818557924566390[59] = 0.0;
   out_6499818557924566390[60] = 1.0;
   out_6499818557924566390[61] = 0.0;
   out_6499818557924566390[62] = 0.0;
   out_6499818557924566390[63] = 0.0;
   out_6499818557924566390[64] = 0.0;
   out_6499818557924566390[65] = 0.0;
   out_6499818557924566390[66] = 0.0;
   out_6499818557924566390[67] = 0.0;
   out_6499818557924566390[68] = 0.0;
   out_6499818557924566390[69] = 0.0;
   out_6499818557924566390[70] = 1.0;
   out_6499818557924566390[71] = 0.0;
   out_6499818557924566390[72] = 0.0;
   out_6499818557924566390[73] = 0.0;
   out_6499818557924566390[74] = 0.0;
   out_6499818557924566390[75] = 0.0;
   out_6499818557924566390[76] = 0.0;
   out_6499818557924566390[77] = 0.0;
   out_6499818557924566390[78] = 0.0;
   out_6499818557924566390[79] = 0.0;
   out_6499818557924566390[80] = 1.0;
}
void f_fun(double *state, double dt, double *out_6543708270342745042) {
   out_6543708270342745042[0] = state[0];
   out_6543708270342745042[1] = state[1];
   out_6543708270342745042[2] = state[2];
   out_6543708270342745042[3] = state[3];
   out_6543708270342745042[4] = state[4];
   out_6543708270342745042[5] = dt*(stiffness_front*(-state[2] - state[3] + state[7])*state[0]/state[1] + (-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/state[4] + ((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4])*state[6] - 9.8100000000000005*state[8]) + state[5];
   out_6543708270342745042[6] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*state[4])) + state[6];
   out_6543708270342745042[7] = state[7];
   out_6543708270342745042[8] = state[8];
}
void F_fun(double *state, double dt, double *out_2170867416543958454) {
   out_2170867416543958454[0] = 1;
   out_2170867416543958454[1] = 0;
   out_2170867416543958454[2] = 0;
   out_2170867416543958454[3] = 0;
   out_2170867416543958454[4] = 0;
   out_2170867416543958454[5] = 0;
   out_2170867416543958454[6] = 0;
   out_2170867416543958454[7] = 0;
   out_2170867416543958454[8] = 0;
   out_2170867416543958454[9] = 0;
   out_2170867416543958454[10] = 1;
   out_2170867416543958454[11] = 0;
   out_2170867416543958454[12] = 0;
   out_2170867416543958454[13] = 0;
   out_2170867416543958454[14] = 0;
   out_2170867416543958454[15] = 0;
   out_2170867416543958454[16] = 0;
   out_2170867416543958454[17] = 0;
   out_2170867416543958454[18] = 0;
   out_2170867416543958454[19] = 0;
   out_2170867416543958454[20] = 1;
   out_2170867416543958454[21] = 0;
   out_2170867416543958454[22] = 0;
   out_2170867416543958454[23] = 0;
   out_2170867416543958454[24] = 0;
   out_2170867416543958454[25] = 0;
   out_2170867416543958454[26] = 0;
   out_2170867416543958454[27] = 0;
   out_2170867416543958454[28] = 0;
   out_2170867416543958454[29] = 0;
   out_2170867416543958454[30] = 1;
   out_2170867416543958454[31] = 0;
   out_2170867416543958454[32] = 0;
   out_2170867416543958454[33] = 0;
   out_2170867416543958454[34] = 0;
   out_2170867416543958454[35] = 0;
   out_2170867416543958454[36] = 0;
   out_2170867416543958454[37] = 0;
   out_2170867416543958454[38] = 0;
   out_2170867416543958454[39] = 0;
   out_2170867416543958454[40] = 1;
   out_2170867416543958454[41] = 0;
   out_2170867416543958454[42] = 0;
   out_2170867416543958454[43] = 0;
   out_2170867416543958454[44] = 0;
   out_2170867416543958454[45] = dt*(stiffness_front*(-state[2] - state[3] + state[7])/state[1] + (-stiffness_front - stiffness_rear)*state[5]/state[4] + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[6]/state[4]);
   out_2170867416543958454[46] = -dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/pow(state[1], 2);
   out_2170867416543958454[47] = -dt*stiffness_front*state[0]/state[1];
   out_2170867416543958454[48] = -dt*stiffness_front*state[0]/state[1];
   out_2170867416543958454[49] = dt*(-(-stiffness_front*state[0] - stiffness_rear*state[0])*state[5]/pow(state[4], 2) + (-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/pow(state[4], 2) - 1)*state[6]);
   out_2170867416543958454[50] = dt*(-stiffness_front*state[0] - stiffness_rear*state[0])/state[4] + 1;
   out_2170867416543958454[51] = dt*((-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/state[4] - state[4]);
   out_2170867416543958454[52] = dt*stiffness_front*state[0]/state[1];
   out_2170867416543958454[53] = -9.8100000000000005*dt;
   out_2170867416543958454[54] = dt*(center_to_front*stiffness_front*(-state[2] - state[3] + state[7])/(rotational_inertia*state[1]) + (-center_to_front*stiffness_front + center_to_rear*stiffness_rear)*state[5]/(rotational_inertia*state[4]) + (-pow(center_to_front, 2)*stiffness_front - pow(center_to_rear, 2)*stiffness_rear)*state[6]/(rotational_inertia*state[4]));
   out_2170867416543958454[55] = -center_to_front*dt*stiffness_front*(-state[2] - state[3] + state[7])*state[0]/(rotational_inertia*pow(state[1], 2));
   out_2170867416543958454[56] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_2170867416543958454[57] = -center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_2170867416543958454[58] = dt*(-(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])*state[5]/(rotational_inertia*pow(state[4], 2)) - (-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])*state[6]/(rotational_inertia*pow(state[4], 2)));
   out_2170867416543958454[59] = dt*(-center_to_front*stiffness_front*state[0] + center_to_rear*stiffness_rear*state[0])/(rotational_inertia*state[4]);
   out_2170867416543958454[60] = dt*(-pow(center_to_front, 2)*stiffness_front*state[0] - pow(center_to_rear, 2)*stiffness_rear*state[0])/(rotational_inertia*state[4]) + 1;
   out_2170867416543958454[61] = center_to_front*dt*stiffness_front*state[0]/(rotational_inertia*state[1]);
   out_2170867416543958454[62] = 0;
   out_2170867416543958454[63] = 0;
   out_2170867416543958454[64] = 0;
   out_2170867416543958454[65] = 0;
   out_2170867416543958454[66] = 0;
   out_2170867416543958454[67] = 0;
   out_2170867416543958454[68] = 0;
   out_2170867416543958454[69] = 0;
   out_2170867416543958454[70] = 1;
   out_2170867416543958454[71] = 0;
   out_2170867416543958454[72] = 0;
   out_2170867416543958454[73] = 0;
   out_2170867416543958454[74] = 0;
   out_2170867416543958454[75] = 0;
   out_2170867416543958454[76] = 0;
   out_2170867416543958454[77] = 0;
   out_2170867416543958454[78] = 0;
   out_2170867416543958454[79] = 0;
   out_2170867416543958454[80] = 1;
}
void h_25(double *state, double *unused, double *out_8114969045406334770) {
   out_8114969045406334770[0] = state[6];
}
void H_25(double *state, double *unused, double *out_7043233690600320386) {
   out_7043233690600320386[0] = 0;
   out_7043233690600320386[1] = 0;
   out_7043233690600320386[2] = 0;
   out_7043233690600320386[3] = 0;
   out_7043233690600320386[4] = 0;
   out_7043233690600320386[5] = 0;
   out_7043233690600320386[6] = 1;
   out_7043233690600320386[7] = 0;
   out_7043233690600320386[8] = 0;
}
void h_24(double *state, double *unused, double *out_272273663433472400) {
   out_272273663433472400[0] = state[4];
   out_272273663433472400[1] = state[5];
}
void H_24(double *state, double *unused, double *out_4866019266993170413) {
   out_4866019266993170413[0] = 0;
   out_4866019266993170413[1] = 0;
   out_4866019266993170413[2] = 0;
   out_4866019266993170413[3] = 0;
   out_4866019266993170413[4] = 1;
   out_4866019266993170413[5] = 0;
   out_4866019266993170413[6] = 0;
   out_4866019266993170413[7] = 0;
   out_4866019266993170413[8] = 0;
   out_4866019266993170413[9] = 0;
   out_4866019266993170413[10] = 0;
   out_4866019266993170413[11] = 0;
   out_4866019266993170413[12] = 0;
   out_4866019266993170413[13] = 0;
   out_4866019266993170413[14] = 1;
   out_4866019266993170413[15] = 0;
   out_4866019266993170413[16] = 0;
   out_4866019266993170413[17] = 0;
}
void h_30(double *state, double *unused, double *out_6694325500049194496) {
   out_6694325500049194496[0] = state[4];
}
void H_30(double *state, double *unused, double *out_4524900732093071759) {
   out_4524900732093071759[0] = 0;
   out_4524900732093071759[1] = 0;
   out_4524900732093071759[2] = 0;
   out_4524900732093071759[3] = 0;
   out_4524900732093071759[4] = 1;
   out_4524900732093071759[5] = 0;
   out_4524900732093071759[6] = 0;
   out_4524900732093071759[7] = 0;
   out_4524900732093071759[8] = 0;
}
void h_26(double *state, double *unused, double *out_6750745305999511475) {
   out_6750745305999511475[0] = state[7];
}
void H_26(double *state, double *unused, double *out_7662007064235175006) {
   out_7662007064235175006[0] = 0;
   out_7662007064235175006[1] = 0;
   out_7662007064235175006[2] = 0;
   out_7662007064235175006[3] = 0;
   out_7662007064235175006[4] = 0;
   out_7662007064235175006[5] = 0;
   out_7662007064235175006[6] = 0;
   out_7662007064235175006[7] = 1;
   out_7662007064235175006[8] = 0;
}
void h_27(double *state, double *unused, double *out_679825610977633957) {
   out_679825610977633957[0] = state[3];
}
void H_27(double *state, double *unused, double *out_2301306660909128542) {
   out_2301306660909128542[0] = 0;
   out_2301306660909128542[1] = 0;
   out_2301306660909128542[2] = 0;
   out_2301306660909128542[3] = 1;
   out_2301306660909128542[4] = 0;
   out_2301306660909128542[5] = 0;
   out_2301306660909128542[6] = 0;
   out_2301306660909128542[7] = 0;
   out_2301306660909128542[8] = 0;
}
void h_29(double *state, double *unused, double *out_6091009615372716979) {
   out_6091009615372716979[0] = state[1];
}
void H_29(double *state, double *unused, double *out_4014669387778679575) {
   out_4014669387778679575[0] = 0;
   out_4014669387778679575[1] = 1;
   out_4014669387778679575[2] = 0;
   out_4014669387778679575[3] = 0;
   out_4014669387778679575[4] = 0;
   out_4014669387778679575[5] = 0;
   out_4014669387778679575[6] = 0;
   out_4014669387778679575[7] = 0;
   out_4014669387778679575[8] = 0;
}
void h_28(double *state, double *unused, double *out_8970608998465920519) {
   out_8970608998465920519[0] = state[0];
}
void H_28(double *state, double *unused, double *out_9097068404848210149) {
   out_9097068404848210149[0] = 1;
   out_9097068404848210149[1] = 0;
   out_9097068404848210149[2] = 0;
   out_9097068404848210149[3] = 0;
   out_9097068404848210149[4] = 0;
   out_9097068404848210149[5] = 0;
   out_9097068404848210149[6] = 0;
   out_9097068404848210149[7] = 0;
   out_9097068404848210149[8] = 0;
}
void h_31(double *state, double *unused, double *out_2871216264054328521) {
   out_2871216264054328521[0] = state[8];
}
void H_31(double *state, double *unused, double *out_7035798962001823530) {
   out_7035798962001823530[0] = 0;
   out_7035798962001823530[1] = 0;
   out_7035798962001823530[2] = 0;
   out_7035798962001823530[3] = 0;
   out_7035798962001823530[4] = 0;
   out_7035798962001823530[5] = 0;
   out_7035798962001823530[6] = 0;
   out_7035798962001823530[7] = 0;
   out_7035798962001823530[8] = 1;
}
#include <eigen3/Eigen/Dense>
#include <iostream>

typedef Eigen::Matrix<double, DIM, DIM, Eigen::RowMajor> DDM;
typedef Eigen::Matrix<double, EDIM, EDIM, Eigen::RowMajor> EEM;
typedef Eigen::Matrix<double, DIM, EDIM, Eigen::RowMajor> DEM;

void predict(double *in_x, double *in_P, double *in_Q, double dt) {
  typedef Eigen::Matrix<double, MEDIM, MEDIM, Eigen::RowMajor> RRM;

  double nx[DIM] = {0};
  double in_F[EDIM*EDIM] = {0};

  // functions from sympy
  f_fun(in_x, dt, nx);
  F_fun(in_x, dt, in_F);


  EEM F(in_F);
  EEM P(in_P);
  EEM Q(in_Q);

  RRM F_main = F.topLeftCorner(MEDIM, MEDIM);
  P.topLeftCorner(MEDIM, MEDIM) = (F_main * P.topLeftCorner(MEDIM, MEDIM)) * F_main.transpose();
  P.topRightCorner(MEDIM, EDIM - MEDIM) = F_main * P.topRightCorner(MEDIM, EDIM - MEDIM);
  P.bottomLeftCorner(EDIM - MEDIM, MEDIM) = P.bottomLeftCorner(EDIM - MEDIM, MEDIM) * F_main.transpose();

  P = P + dt*Q;

  // copy out state
  memcpy(in_x, nx, DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
}

// note: extra_args dim only correct when null space projecting
// otherwise 1
template <int ZDIM, int EADIM, bool MAHA_TEST>
void update(double *in_x, double *in_P, Hfun h_fun, Hfun H_fun, Hfun Hea_fun, double *in_z, double *in_R, double *in_ea, double MAHA_THRESHOLD) {
  typedef Eigen::Matrix<double, ZDIM, ZDIM, Eigen::RowMajor> ZZM;
  typedef Eigen::Matrix<double, ZDIM, DIM, Eigen::RowMajor> ZDM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, EDIM, Eigen::RowMajor> XEM;
  //typedef Eigen::Matrix<double, EDIM, ZDIM, Eigen::RowMajor> EZM;
  typedef Eigen::Matrix<double, Eigen::Dynamic, 1> X1M;
  typedef Eigen::Matrix<double, Eigen::Dynamic, Eigen::Dynamic, Eigen::RowMajor> XXM;

  double in_hx[ZDIM] = {0};
  double in_H[ZDIM * DIM] = {0};
  double in_H_mod[EDIM * DIM] = {0};
  double delta_x[EDIM] = {0};
  double x_new[DIM] = {0};


  // state x, P
  Eigen::Matrix<double, ZDIM, 1> z(in_z);
  EEM P(in_P);
  ZZM pre_R(in_R);

  // functions from sympy
  h_fun(in_x, in_ea, in_hx);
  H_fun(in_x, in_ea, in_H);
  ZDM pre_H(in_H);

  // get y (y = z - hx)
  Eigen::Matrix<double, ZDIM, 1> pre_y(in_hx); pre_y = z - pre_y;
  X1M y; XXM H; XXM R;
  if (Hea_fun){
    typedef Eigen::Matrix<double, ZDIM, EADIM, Eigen::RowMajor> ZAM;
    double in_Hea[ZDIM * EADIM] = {0};
    Hea_fun(in_x, in_ea, in_Hea);
    ZAM Hea(in_Hea);
    XXM A = Hea.transpose().fullPivLu().kernel();


    y = A.transpose() * pre_y;
    H = A.transpose() * pre_H;
    R = A.transpose() * pre_R * A;
  } else {
    y = pre_y;
    H = pre_H;
    R = pre_R;
  }
  // get modified H
  H_mod_fun(in_x, in_H_mod);
  DEM H_mod(in_H_mod);
  XEM H_err = H * H_mod;

  // Do mahalobis distance test
  if (MAHA_TEST){
    XXM a = (H_err * P * H_err.transpose() + R).inverse();
    double maha_dist = y.transpose() * a * y;
    if (maha_dist > MAHA_THRESHOLD){
      R = 1.0e16 * R;
    }
  }

  // Outlier resilient weighting
  double weight = 1;//(1.5)/(1 + y.squaredNorm()/R.sum());

  // kalman gains and I_KH
  XXM S = ((H_err * P) * H_err.transpose()) + R/weight;
  XEM KT = S.fullPivLu().solve(H_err * P.transpose());
  //EZM K = KT.transpose(); TODO: WHY DOES THIS NOT COMPILE?
  //EZM K = S.fullPivLu().solve(H_err * P.transpose()).transpose();
  //std::cout << "Here is the matrix rot:\n" << K << std::endl;
  EEM I_KH = Eigen::Matrix<double, EDIM, EDIM>::Identity() - (KT.transpose() * H_err);

  // update state by injecting dx
  Eigen::Matrix<double, EDIM, 1> dx(delta_x);
  dx  = (KT.transpose() * y);
  memcpy(delta_x, dx.data(), EDIM * sizeof(double));
  err_fun(in_x, delta_x, x_new);
  Eigen::Matrix<double, DIM, 1> x(x_new);

  // update cov
  P = ((I_KH * P) * I_KH.transpose()) + ((KT.transpose() * R) * KT);

  // copy out state
  memcpy(in_x, x.data(), DIM * sizeof(double));
  memcpy(in_P, P.data(), EDIM * EDIM * sizeof(double));
  memcpy(in_z, y.data(), y.rows() * sizeof(double));
}




}
extern "C" {

void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_25, H_25, NULL, in_z, in_R, in_ea, MAHA_THRESH_25);
}
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<2, 3, 0>(in_x, in_P, h_24, H_24, NULL, in_z, in_R, in_ea, MAHA_THRESH_24);
}
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_30, H_30, NULL, in_z, in_R, in_ea, MAHA_THRESH_30);
}
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_26, H_26, NULL, in_z, in_R, in_ea, MAHA_THRESH_26);
}
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_27, H_27, NULL, in_z, in_R, in_ea, MAHA_THRESH_27);
}
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_29, H_29, NULL, in_z, in_R, in_ea, MAHA_THRESH_29);
}
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_28, H_28, NULL, in_z, in_R, in_ea, MAHA_THRESH_28);
}
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea) {
  update<1, 3, 0>(in_x, in_P, h_31, H_31, NULL, in_z, in_R, in_ea, MAHA_THRESH_31);
}
void car_err_fun(double *nom_x, double *delta_x, double *out_1295744778515267649) {
  err_fun(nom_x, delta_x, out_1295744778515267649);
}
void car_inv_err_fun(double *nom_x, double *true_x, double *out_1460908610753608115) {
  inv_err_fun(nom_x, true_x, out_1460908610753608115);
}
void car_H_mod_fun(double *state, double *out_6499818557924566390) {
  H_mod_fun(state, out_6499818557924566390);
}
void car_f_fun(double *state, double dt, double *out_6543708270342745042) {
  f_fun(state,  dt, out_6543708270342745042);
}
void car_F_fun(double *state, double dt, double *out_2170867416543958454) {
  F_fun(state,  dt, out_2170867416543958454);
}
void car_h_25(double *state, double *unused, double *out_8114969045406334770) {
  h_25(state, unused, out_8114969045406334770);
}
void car_H_25(double *state, double *unused, double *out_7043233690600320386) {
  H_25(state, unused, out_7043233690600320386);
}
void car_h_24(double *state, double *unused, double *out_272273663433472400) {
  h_24(state, unused, out_272273663433472400);
}
void car_H_24(double *state, double *unused, double *out_4866019266993170413) {
  H_24(state, unused, out_4866019266993170413);
}
void car_h_30(double *state, double *unused, double *out_6694325500049194496) {
  h_30(state, unused, out_6694325500049194496);
}
void car_H_30(double *state, double *unused, double *out_4524900732093071759) {
  H_30(state, unused, out_4524900732093071759);
}
void car_h_26(double *state, double *unused, double *out_6750745305999511475) {
  h_26(state, unused, out_6750745305999511475);
}
void car_H_26(double *state, double *unused, double *out_7662007064235175006) {
  H_26(state, unused, out_7662007064235175006);
}
void car_h_27(double *state, double *unused, double *out_679825610977633957) {
  h_27(state, unused, out_679825610977633957);
}
void car_H_27(double *state, double *unused, double *out_2301306660909128542) {
  H_27(state, unused, out_2301306660909128542);
}
void car_h_29(double *state, double *unused, double *out_6091009615372716979) {
  h_29(state, unused, out_6091009615372716979);
}
void car_H_29(double *state, double *unused, double *out_4014669387778679575) {
  H_29(state, unused, out_4014669387778679575);
}
void car_h_28(double *state, double *unused, double *out_8970608998465920519) {
  h_28(state, unused, out_8970608998465920519);
}
void car_H_28(double *state, double *unused, double *out_9097068404848210149) {
  H_28(state, unused, out_9097068404848210149);
}
void car_h_31(double *state, double *unused, double *out_2871216264054328521) {
  h_31(state, unused, out_2871216264054328521);
}
void car_H_31(double *state, double *unused, double *out_7035798962001823530) {
  H_31(state, unused, out_7035798962001823530);
}
void car_predict(double *in_x, double *in_P, double *in_Q, double dt) {
  predict(in_x, in_P, in_Q, dt);
}
void car_set_rotational_inertia(double x) {
  set_rotational_inertia(x);
}
void car_set_center_to_front(double x) {
  set_center_to_front(x);
}
void car_set_center_to_rear(double x) {
  set_center_to_rear(x);
}
void car_set_stiffness_front(double x) {
  set_stiffness_front(x);
}
void car_set_stiffness_rear(double x) {
  set_stiffness_rear(x);
}
}

const EKF car = {
  .name = "car",
  .kinds = { 25, 24, 30, 26, 27, 29, 28, 31 },
  .feature_kinds = {  },
  .f_fun = car_f_fun,
  .F_fun = car_F_fun,
  .err_fun = car_err_fun,
  .inv_err_fun = car_inv_err_fun,
  .H_mod_fun = car_H_mod_fun,
  .predict = car_predict,
  .hs = {
    { 25, car_h_25 },
    { 24, car_h_24 },
    { 30, car_h_30 },
    { 26, car_h_26 },
    { 27, car_h_27 },
    { 29, car_h_29 },
    { 28, car_h_28 },
    { 31, car_h_31 },
  },
  .Hs = {
    { 25, car_H_25 },
    { 24, car_H_24 },
    { 30, car_H_30 },
    { 26, car_H_26 },
    { 27, car_H_27 },
    { 29, car_H_29 },
    { 28, car_H_28 },
    { 31, car_H_31 },
  },
  .updates = {
    { 25, car_update_25 },
    { 24, car_update_24 },
    { 30, car_update_30 },
    { 26, car_update_26 },
    { 27, car_update_27 },
    { 29, car_update_29 },
    { 28, car_update_28 },
    { 31, car_update_31 },
  },
  .Hes = {
  },
  .sets = {
    { "rotational_inertia", car_set_rotational_inertia },
    { "center_to_front", car_set_center_to_front },
    { "center_to_rear", car_set_center_to_rear },
    { "stiffness_front", car_set_stiffness_front },
    { "stiffness_rear", car_set_stiffness_rear },
  },
  .extra_routines = {
  },
};

ekf_lib_init(car)
